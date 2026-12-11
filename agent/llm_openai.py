"""Streamed turn with a manual tool loop for OpenAI-compatible providers (Gemini, Groq).

Same interface as ClaudeAgent: respond(session) yields spoken text; last_turn holds the result.

Provider notes
- Tool schemas are converted to OpenAI function format. Nullable parameters ({"type": ["number","null"]})
  become optional parameters, since providers differ on type arrays; an omitted one is passed to the
  tool as None.
- Each assistant tool call is echoed back with every extra field the provider returned (Gemini 3 puts
  its thought signature there), so multi-step tool use keeps the model's reasoning state.
- Free tiers get overloaded. If a model is overloaded (5xx), times out or is rate-limited before any
  output, the request moves to the next model in the provider's fallback list instead of retrying for
  minutes. Once a model has answered in a call, the call stays on it (thought signatures are model-specific).
"""
import json
import time

import httpx
import openai

from agent.llm import MAX_TOOL_ROUNDS, TurnResult
from agent.prompts import error_line, system_prompt
from agent.session import CallSession
from config import CONFIG, PROVIDERS
from rag.tools import TOOL_SCHEMAS, run_tool


def _openai_tool(tool: dict) -> dict:
    schema = tool["input_schema"]
    props, required = {}, []
    for name, spec in schema["properties"].items():
        spec = dict(spec)
        types = spec.get("type")
        if isinstance(types, list):
            spec["type"] = next(t for t in types if t != "null")
        else:
            required.append(name)
        props[name] = spec
    return {"type": "function", "function": {
        "name": tool["name"], "description": tool["description"],
        "parameters": {"type": "object", "properties": props, "required": required},
    }}


OPENAI_TOOLS = [_openai_tool(t) for t in TOOL_SCHEMAS]
_ALL_PARAMS = {t["name"]: list(t["input_schema"]["properties"]) for t in TOOL_SCHEMAS}


TRANSIENT = (openai.InternalServerError, openai.APITimeoutError, openai.RateLimitError, openai.APIConnectionError)
# A voice caller can't wait 20 s: if the model sends nothing for READ_TIMEOUT_S (overloaded free tier, bad network),
# give up on it and let the fallback model answer. Applies between streamed chunks too, so a stall mid-reply ends
# the turn with the error line instead of leaving the caller in silence.
CONNECT_TIMEOUT_S = 5.0
READ_TIMEOUT_S = 8.0


def make_client(provider: str, read_timeout_s: float = READ_TIMEOUT_S) -> openai.OpenAI:
    """Live turns use the short read timeout; offline work (summaries, evals) passes a longer one."""
    import os

    info = PROVIDERS[provider]
    # No SDK retries: a stalled model moves straight to the next model in the fallback chain instead of
    # waiting out the timeout twice (that doubled dead air to 40-80 s in live calls).
    return openai.OpenAI(api_key=os.getenv(info["key_env"]), base_url=info["base_url"], max_retries=0,
                         timeout=httpx.Timeout(read_timeout_s, connect=CONNECT_TIMEOUT_S))


# A model that answered 429 (quota / rate limit) is skipped for a while instead of being tried on every turn.
RATE_LIMIT_COOLDOWN_S = 600
LAST_RESORT_TIMEOUT_S = 25.0  # when no fallback is left, a slow answer beats an error
WARM_TIMEOUT_S = 10.0  # call-start warm-up (OpenAICompatAgent.warm): runs in the background, never blocks a turn
WARM_MAX_TOKENS = 64   # includes thinking tokens; the reply itself is thrown away
_cooling: dict[str, float] = {}


def note_rate_limited(model: str) -> None:
    _cooling[model] = time.time() + RATE_LIMIT_COOLDOWN_S


def available(models: list[str]) -> list[str]:
    """The models not cooling down after a 429; if all are, try them all anyway."""
    now = time.time()
    ok = [m for m in models if _cooling.get(m, 0) <= now]
    return ok or list(models)


def model_chain(provider: str, model: str) -> list[str]:
    return [model] + [m for m in PROVIDERS[provider].get("fallback_models", []) if m != model]


def _prepend(first, rest):
    yield first
    yield from rest


def _fill_optional(name: str, args: dict) -> dict:
    """Optional (nullable) parameters the model left out are passed to the tool as None."""
    return {**{p: None for p in _ALL_PARAMS.get(name, [])}, **args} if isinstance(args, dict) else args


def _add_usage(total: dict, usage) -> None:
    """Add one request's usage (counted once per request, not once per chunk)."""
    if usage is None:
        return
    total["input_tokens"] += usage.prompt_tokens or 0
    total["output_tokens"] += usage.completion_tokens or 0
    details = getattr(usage, "prompt_tokens_details", None)
    total["cache_read_input_tokens"] += getattr(details, "cached_tokens", 0) or 0


class OpenAICompatAgent:
    def __init__(self, provider: str | None = None, client: openai.OpenAI | None = None,
                 model: str | None = None, effort: str | None = None):
        self.provider = provider or CONFIG.provider
        self.client = client or make_client(self.provider)
        self.model = model or (CONFIG.model if self.provider == CONFIG.provider else PROVIDERS[self.provider]["model"])
        self.models = model_chain(self.provider, self.model)
        self.effort = effort or CONFIG.live_effort
        self.last_turn = TurnResult()
        self.fallback_log: list[dict] = []
        # Overridable per call (custom demo agents, agent/custom.py): system prompt, tools ([] = none), apology line.
        self.system: str | None = None
        self.tools: list | None = None
        self.apology = error_line

    def _request_extras(self) -> dict:
        tools = OPENAI_TOOLS if self.tools is None else self.tools
        return {"tools": tools, "tool_choice": "auto"} if tools else {}

    def _stream(self, session: CallSession):
        """Open a stream on the first model in the chain that accepts the request."""
        last_error = None
        chain = available(self.models)
        for i, model in enumerate(chain):
            last = i == len(chain) - 1
            try:
                stream = self._create(session, model, LAST_RESORT_TIMEOUT_S if last else None)
                first = next(stream, None)  # surfaces 5xx / timeouts before any output is spoken
            except TRANSIENT as e:
                last_error = e
                if isinstance(e, openai.RateLimitError):
                    note_rate_limited(model)
                self.fallback_log.append({"model": model, "error": f"{type(e).__name__} {getattr(e, 'status_code', '')}".strip()})
                continue
            if model != self.models[0]:
                self.models = self.models[self.models.index(model):]  # stay on the model that answered
                self.model = model
            return _prepend(first, stream) if first is not None else iter(())
        raise last_error

    def warm(self) -> dict:
        """One tiny request at call start, while the greeting plays: opens this call's HTTPS connection to the
        provider and sends the same prefix as a real turn (system prompt + tools), so Gemini's implicit prompt cache
        holds it for the caller's first question. Never raises; a 429 here marks the model as cooling, so the first
        real turn goes straight to the fallback instead of waiting on it."""
        model = available(self.models)[0]
        t0 = time.perf_counter()
        try:
            client = self.client
            if hasattr(client, "with_options"):
                client = client.with_options(timeout=httpx.Timeout(WARM_TIMEOUT_S, connect=CONNECT_TIMEOUT_S))
            client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": self.system or system_prompt()}, {"role": "user", "content": "Hello."}],
                **self._request_extras(),
                reasoning_effort=self.effort,
                max_completion_tokens=WARM_MAX_TOKENS,
            )
            error = None
        except Exception as e:  # a failed warm-up costs nothing: the real turn has its own fallbacks
            if isinstance(e, openai.RateLimitError):
                note_rate_limited(model)
            error = f"{type(e).__name__} {getattr(e, 'status_code', '')}".strip()
        return {"model": model, "ms": round((time.perf_counter() - t0) * 1000), "error": error}

    def _create(self, session: CallSession, model: str, read_timeout_s: float | None = None):
        client = self.client
        if read_timeout_s and hasattr(client, "with_options"):
            client = client.with_options(timeout=httpx.Timeout(read_timeout_s, connect=CONNECT_TIMEOUT_S))
        return client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": self.system or system_prompt()}, *session.api_messages],
            **self._request_extras(),
            reasoning_effort=self.effort,
            max_completion_tokens=CONFIG.live_max_tokens,
            stream=True,
            stream_options={"include_usage": True},
        )

    def respond(self, session: CallSession):
        result = TurnResult()
        self.last_turn = result
        t0 = time.perf_counter()
        usage_total = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        for _round in range(MAX_TOOL_ROUNDS + 1):
            text, calls, finish, round_usage = "", {}, None, None
            try:
                for chunk in self._stream(session):
                    if chunk.usage:  # some providers repeat (cumulative) usage on several chunks: keep the last
                        round_usage = chunk.usage
                    if not chunk.choices:
                        continue
                    choice = chunk.choices[0]
                    finish = choice.finish_reason or finish
                    delta = choice.delta
                    if delta.content:
                        if "first_text" not in result.latency_ms:
                            result.latency_ms["first_text"] = round((time.perf_counter() - t0) * 1000)
                        text += delta.content
                        result.text += delta.content
                        yield delta.content
                    for tc in delta.tool_calls or []:
                        entry = calls.setdefault(tc.index if tc.index is not None else len(calls),
                                                 {"id": None, "name": "", "arguments": "", "extra": {}})
                        if tc.id:
                            entry["id"] = tc.id
                        if tc.function and tc.function.name:
                            entry["name"] += tc.function.name
                        if tc.function and tc.function.arguments:
                            entry["arguments"] += tc.function.arguments
                        entry["extra"].update(tc.model_extra or {})
            except openai.APIError as e:
                _add_usage(usage_total, round_usage)
                result.stop_reason = f"error:{type(e).__name__}"
                line = (" " if result.text and not result.text.endswith((" ", "\n")) else "") + self.apology(session.language)
                result.text += line
                yield line
                session.add_message({"role": "assistant", "content": (text + line).strip()})
                break

            _add_usage(usage_total, round_usage)
            result.stop_reason = finish
            tool_calls = []
            for i, c in sorted(calls.items()):
                tool_calls.append({"id": c["id"] or f"call_{i}", "type": "function",
                                   "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}, **c["extra"]})
            if tool_calls and finish == "length":
                # Truncated tool arguments: don't run them, and don't keep them in the history either. An assistant
                # message with tool_calls but no tool results after it is rejected by the API, which would fail
                # every later turn of the call.
                tool_calls = []
            message = {"role": "assistant", "content": text or None}
            if tool_calls:
                message["tool_calls"] = tool_calls
            session.add_message(message)
            if not tool_calls:
                break

            tool_messages, records = [], []
            for tc in tool_calls:
                name = tc["function"]["name"]
                t_tool = time.perf_counter()
                try:
                    args = json.loads(tc["function"]["arguments"])
                except json.JSONDecodeError:
                    args = None
                if isinstance(args, dict):
                    output, is_error = run_tool(name, _fill_optional(name, args), session)
                else:
                    output, is_error = json.dumps({"error": "INVALID_JSON arguments"}), True
                records.append({"name": name, "input": args, "is_error": is_error, "output": json.loads(output),
                                "ms": round((time.perf_counter() - t_tool) * 1000, 1)})
                tool_messages.append({"role": "tool", "tool_call_id": tc["id"], "content": output})
            result.tool_calls.extend(records)
            session.add_tool_results(tool_messages, records)
            if result.text and not result.text.endswith((" ", "\n")):
                result.text += " "
                yield " "

        if not result.text.strip():
            # Nothing to say (tool rounds used up, or an empty answer): the caller would hear silence.
            line = self.apology(session.language)
            result.text = line
            yield line
            session.add_message({"role": "assistant", "content": line})
            if not result.stop_reason or not str(result.stop_reason).startswith("error"):
                result.stop_reason = f"empty:{result.stop_reason}"
        result.usage = usage_total
        result.latency_ms["total"] = round((time.perf_counter() - t0) * 1000)
        result.text = result.text.strip()
        result.model = self.model
        result.fallbacks = list(self.fallback_log)
        self.fallback_log.clear()
