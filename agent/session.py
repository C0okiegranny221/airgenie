"""CallSession: the memory of one call.

- api_messages: exactly what is sent to the LLM, in the active provider's message format. Append-only:
  assistant turns are appended exactly as returned (Claude: full response.content with thinking and
  tool_use blocks; OpenAI-compatible: the message with its tool_calls and any provider extras such as
  Gemini thought signatures), never edited, so cached prefixes and reasoning state stay valid.
- turns: a readable record per caller turn, written to calls/<call_id>/transcript.jsonl as soon as
  the turn completes.
- Retrieved passages are sent once per call; later turns only carry passages not sent before. Passages older
  than KEEP_PASSAGE_TURNS caller turns are removed from the history (and become sendable again), so every
  request stays small; the assistant's spoken answers stay, so the call's memory is unaffected.
"""
import datetime as dt
import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from agent import caller_details as details_mod
from config import CONFIG

KEEP_PASSAGE_TURNS = 2
_PASSAGES_RE = re.compile(r"<policy_passages>\n.*?\n</policy_passages>", re.S)
PRUNED = "<policy_passages>(passages from earlier turns removed; they are retrieved again when relevant)</policy_passages>"


def _no_contacts(text: str) -> str:
    """Policy passages without IndiGo's phone numbers and emails: this demo isn't IndiGo, and callers who want a
    person get the "Talk to a person" button instead (agent/pipeline.redact_contacts catches the rest)."""
    from agent.pipeline import CONTACT_RE

    return CONTACT_RE.sub("[contact details removed]", text)


@dataclass
class CallSession:
    call_id: str = field(default_factory=lambda: dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
    started_at: str = field(default_factory=lambda: dt.datetime.now().isoformat(timespec="seconds"))
    mode: str = "text"  # text | voice
    api_messages: list = field(default_factory=list)
    turns: list = field(default_factory=list)
    caller_details: dict = field(default_factory=dict)
    sent_chunk_ids: set = field(default_factory=set)
    pending_latency: dict = field(default_factory=dict)
    # Reply language for the whole call (english | hinglish): decided by the caller's first real turn, then fixed,
    # so the agent doesn't flip between Hindi and English mid-call. turn_language is what this turn's words look
    # like (retrieval uses it: the reranker is English-only).
    # An extra language picked on the page (agent/languages.py: spanish, french, italian, portuguese) is fixed from the
    # start of the call by set_language, and is then also every turn's language.
    language: str = "english"
    language_locked: bool = False
    turn_language: str = "english"
    language_picked: bool = False
    elderly: bool = False  # elderly mode: slower, simpler replies (agent/caller_mode.py)
    # Mood (agent/sentiment.py): this turn's score, how many turns sounded upset, and whether the call escalated
    # (sticky: offered a person, flagged on the console).
    mood_score: int = 0
    upset_turns: int = 0
    escalated: bool = False
    # Set by the connect_to_person tool during a turn, read by the server after it: "offer" shows the "Talk to a
    # person" button, "connect" rings the support team at once (the caller asked by voice). Any language.
    person_request: str | None = None
    looked_up_pnrs: set = field(default_factory=set)
    _passage_msgs: list = field(default_factory=list)  # (index in api_messages, chunk ids it carries)
    _pending: dict | None = None

    @property
    def dir(self) -> Path:
        d = CONFIG.calls_dir / self.call_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def transcript_path(self) -> Path:
        return self.dir / "transcript.jsonl"

    @property
    def previous_user_text(self) -> str | None:
        return self.turns[-1]["user_text"] if self.turns else None

    def note_details(self, text: str) -> None:
        """Update caller details and language from the new utterance (done before retrieval, which uses them)."""
        from agent import caller_mode, language

        self.caller_details = details_mod.update(self.caller_details, text)
        self.decide_language(text)
        self.note_mood(text)
        if caller_mode.asks_for_elderly_mode(text):
            self.elderly = True  # stays on for the rest of the call (the page's switch can turn it off)

    def note_mood(self, text: str) -> None:
        from agent import sentiment

        self.mood_score = sentiment.score(text)
        if self.mood_score:
            self.upset_turns += 1
        if self.mood_score >= 2 or self.upset_turns >= 2:
            self.escalated = True

    def decide_language(self, text: str) -> str:
        """The call's reply language. The first turn that says enough fixes it for the rest of the call: anything
        Hindi, or three or more words. A bare "hello" or "hi" doesn't decide, so the next turn still can."""
        from agent import language

        if self.language_picked:
            return self.language
        self.turn_language = language.detect(text)
        if not self.language_locked:
            self.language = self.turn_language
            self.language_locked = self.turn_language == "hinglish" or len(text.split()) >= 3
        return self.language

    def set_language(self, lang: str) -> None:
        """Fix the call's language from the page's picker (an extra language), before the first turn."""
        self.language = self.turn_language = lang
        self.language_locked = self.language_picked = True

    def _prune_passages(self) -> None:
        keep = self._passage_msgs[-KEEP_PASSAGE_TURNS:] if KEEP_PASSAGE_TURNS else []
        for idx, chunk_ids in self._passage_msgs[: len(self._passage_msgs) - len(keep)]:
            msg = self.api_messages[idx]
            msg["content"] = _PASSAGES_RE.sub(PRUNED, msg["content"], count=1)
            self.sent_chunk_ids.difference_update(chunk_ids)
        self._passage_msgs = keep

    def add_user_turn(self, text: str, chunks: list, retrieval_query: str = "", extra_context: str | None = None,
                      prefetched_calls: list | None = None) -> None:
        new_chunks = [c for c in chunks if c.chunk_id not in self.sent_chunk_ids]
        parts = []
        if new_chunks:
            passages = "\n".join(
                f'<passage id="{c.chunk_id}" source="{c.title} › {c.section}" page="{c.page}">\n{_no_contacts(c.text)}\n</passage>'
                for c in new_chunks
            )
            parts.append(f"<policy_passages>\n{passages}\n</policy_passages>")
        if extra_context:
            parts.append(extra_context)
        if self.caller_details:
            parts.append(f"<caller_details>{json.dumps(self.caller_details, ensure_ascii=False)}</caller_details>")
        parts.append(f"<caller_language>{self.language}</caller_language>")
        if self.elderly:
            parts.append("<caller_mode>elderly</caller_mode>")
        if self.mood_score:
            parts.append("<caller_mood>upset</caller_mood>")
        parts.append(f"<caller_said>{text}</caller_said>")
        self.api_messages.append({"role": "user", "content": "\n".join(parts)})
        self.sent_chunk_ids.update(c.chunk_id for c in new_chunks)
        if new_chunks:
            self._passage_msgs.append((len(self.api_messages) - 1, [c.chunk_id for c in new_chunks]))
        self._prune_passages()
        self._pending = {
            "turn": len(self.turns) + 1,
            "at": dt.datetime.now().isoformat(timespec="seconds"),
            "user_text": text,
            "retrieval_query": retrieval_query,
            "retrieved": [{"chunk_id": c.chunk_id, "source": f"{c.doc_id} › {c.section}", "score": round(c.score, 3)} for c in chunks],
            "new_chunk_ids": [c.chunk_id for c in new_chunks],
            "caller_details": dict(self.caller_details),
            "language": self.language,
            "elderly": self.elderly,
            "mood_score": self.mood_score,
            "escalated": self.escalated,
            "tool_calls": list(prefetched_calls or []),
        }

    def add_message(self, message: dict) -> None:
        """Append one provider-format message (assistant turn) to the history."""
        self.api_messages.append(message)

    def add_tool_results(self, messages: list[dict], calls: list[dict]) -> None:
        """Append the provider-format tool-result message(s) and record the calls for the transcript."""
        self.api_messages.extend(messages)
        if self._pending is not None:
            self._pending["tool_calls"].extend(calls)

    def finalize_turn(self, assistant_text: str, latency_ms: dict | None = None, usage: dict | None = None,
                      stop_reason: str | None = None, extra: dict | None = None) -> dict:
        record = {**(self._pending or {}), "assistant_text": assistant_text, "latency_ms": latency_ms or {},
                  "usage": usage or {}, "stop_reason": stop_reason, **(extra or {})}
        self.turns.append(record)
        self._pending = None
        with self.transcript_path.open("a") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def ended_at(self) -> str:
        return dt.datetime.now().isoformat(timespec="seconds")
