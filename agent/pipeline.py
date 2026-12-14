"""One caller turn, shared by the text chat and the voice loop:
caller details -> retrieval -> LLM (streamed, with tools) -> turn record."""
import json
import re
import time

from agent import summary as summary_mod
from agent.session import CallSession
from rag.retriever import build_query, retrieve
from rag.tools import find_booking_in_speech, get_booking
from reporting import log_entry, md_table, save_artifact


def run_turn(session: CallSession, agent, text: str):
    """Yield the agent's spoken text for one caller utterance. Call complete_turn() afterwards."""
    t0 = time.perf_counter()
    previous = session.previous_user_text
    session.note_details(text)
    extra, prefetched = _prefetch_booking(session, text)
    t1 = time.perf_counter()
    r = retrieve(text, previous, session.caller_details, language=session.turn_language)
    session.add_user_turn(text, r.chunks, build_query(text, previous, session.caller_details), extra, prefetched)
    session.pending_latency = {"retrieval": round((time.perf_counter() - t0) * 1000),
                               "retrieval_detail": {"prep": round((t1 - t0) * 1000), **r.timings_ms}}
    yield from redact_contacts(strip_tags(agent.respond(session)))


# Phone numbers and emails, Indian formats: landline with STD code ("0124-4973838"), +91 and 10-digit mobiles,
# 1800 toll-free, and email addresses. PNRs, flight numbers, amounts and times don't match.
CONTACT_RE = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    r"|\+?91[\s-]?\d{5}[\s-]?\d{5}(?!\d)"
    r"|(?<!\d)0\d{2,4}[\s-]\d{6,8}(?!\d)"
    r"|(?<!\d)1800[\s-]?\d{3}[\s-]?\d{3,4}(?!\d)"
    r"|(?<![\d,.])[6-9]\d{9}(?![\d,])")
# The unfinished end of a streamed piece: its last word, plus a number before it that may continue ("0124 497…").
_TRAILING_TOKEN_RE = re.compile(r"(?:\+?\d[\d\s-]*\s)?\S*$")


def redact_contacts(pieces):
    """This is a demo, not IndiGo: never read out a real phone number or email (2026-12-11: AirGenie gave IndiGo's
    call-centre numbers and email). Policy passages are redacted before the model sees them (session.py); this
    catches anything the model writes from memory. The last, possibly unfinished word of each piece (and a number
    before it) is held back until the next piece, so an address or number split across pieces is still caught."""
    held = ""
    for piece in pieces:
        text = held + piece
        m = _TRAILING_TOKEN_RE.search(text)
        held, text = (text[m.start():], text[:m.start()]) if m and m.start() < len(text) else ("", text)
        if text := CONTACT_RE.sub("", text):
            yield text
    if held:
        yield CONTACT_RE.sub("", held)


TAG_RE = re.compile(r"</?[a-z_]+>")
TAG_PAIR_RE = re.compile(r"<([a-z_]+)>[^<]{0,80}</\1>")  # <caller_mode>normal</caller_mode>: tag and its content
OPEN_TAG_RE = re.compile(r"<([a-z_]+)>")


def _untag(text: str) -> str:
    return TAG_RE.sub("", TAG_PAIR_RE.sub("", text))


def _hold_from(text: str) -> int:
    """Where an unfinished tag starts at the end of the text (-1 if none): a '<' not yet closed by '>', or an
    opening tag whose closing tag hasn't arrived."""
    cut = text.rfind("<")
    if cut != -1 and ">" not in text[cut:] and len(text) - cut < 40:
        return cut
    opened = list(OPEN_TAG_RE.finditer(text))
    if opened:
        m = opened[-1]
        if f"</{m.group(1)}>" not in text[m.end():] and len(text) - m.start() < 120:
            return m.start()
    return -1


def strip_tags(pieces):
    """Drop message-format tags the model sometimes copies into its reply (2026-12-11: a reply began with
    "<caller_mode>normal</caller_mode>", which would be read aloud), with their content. A tag split across
    streamed pieces is held back until it closes."""
    held = ""
    for piece in pieces:
        text = held + piece
        cut = _hold_from(text)
        held, text = (text[cut:], text[:cut]) if cut != -1 else ("", text)
        if text := _untag(text):
            yield text
    if held:
        yield _untag(held)


def _prefetch_booking(session: CallSession, text: str) -> tuple[str | None, list]:
    """If the caller has given a demo PNR and its last name, look the booking up now (a few ms) and hand the
    result to the model with the turn, so it can answer without a get_booking tool round (~1-3 s each)."""
    found = find_booking_in_speech([t["user_text"] for t in session.turns] + [text], session.language)
    if not found or found[0] in session.looked_up_pnrs:
        return None, []
    t0 = time.perf_counter()
    out = get_booking(*found)
    call = {"name": "get_booking", "input": {"pnr": found[0], "last_name": found[1]}, "is_error": False,
            "output": out, "ms": round((time.perf_counter() - t0) * 1000, 1), "prefetched": True}
    if not out.get("found"):
        return None, []
    session.looked_up_pnrs.add(found[0])
    _remember_booking(session, [call])
    return f"<booking_lookup>{json.dumps(out, ensure_ascii=False, separators=(',', ':'))}</booking_lookup>", [call]


def complete_turn(session: CallSession, agent, extra_latency: dict | None = None) -> dict:
    """Record the finished turn (text, tools, usage, latency) in the session and transcript."""
    turn = agent.last_turn
    latency = {**(extra_latency or {}), **session.pending_latency,
               "llm_first_text": turn.latency_ms.get("first_text"), "llm_total": turn.latency_ms.get("total")}
    _remember_booking(session, turn.tool_calls)
    return session.finalize_turn(turn.text, latency, turn.usage, turn.stop_reason,
                                 extra={"model": turn.model, "model_fallbacks": turn.fallbacks})


def _remember_booking(session: CallSession, tool_calls: list[dict]) -> None:
    """After a successful booking lookup, its facts become caller details (route type filters retrieval)."""
    for call in tool_calls:
        out = call.get("output") or {}
        if call["name"] == "get_booking" and out.get("found"):
            booking, seg = out["booking"], out["segments"][0]
            session.caller_details.update({
                "pnr": booking["pnr"], "route_type": seg["route_type"], "product": booking["product"],
                "payment_mode": booking["payment_mode"], "flight": f"{seg['flight_no']} {seg['from']}-{seg['to']}",
                "flight_status": seg["status"],
            })


def end_call(session: CallSession, reason: str) -> dict | None:
    """Summarise the call and copy transcript + summary into the report."""
    if not session.turns:
        return None
    summary, error = None, ""
    for attempt in (1, 2):  # one retry: a hung-up call once got no summary from a one-off model failure (2026-12-13)
        try:
            summary = summary_mod.generate(session)
            break
        except Exception as e:  # keep the transcript even if the summary fails
            error = f"{type(e).__name__}: {str(e)[:300]}"
            print(f"[summary attempt {attempt} failed: {error}]", flush=True)
            if attempt == 1:
                time.sleep(2)
    files = [save_artifact("calls", f"{session.call_id}_transcript", session.transcript_path.read_text(), "jsonl")]
    if summary:
        files.append(save_artifact("calls", f"{session.call_id}_summary", (session.dir / "summary.md").read_text()))
        files.append(save_artifact("calls", f"{session.call_id}_summary", summary))
    rows = [{"turn": t["turn"], "caller": t["user_text"][:70], "tools": ", ".join(c["name"] for c in t["tool_calls"]) or "-",
             "retrieval_ms": t["latency_ms"].get("retrieval"), "first_text_ms": t["latency_ms"].get("llm_first_text"),
             "cache_read": t["usage"].get("cache_read_input_tokens")} for t in session.turns]
    check = f"\n\nSummary FAILED: {error}" if not summary else \
        f"\n\nSummary figure check: {'passed' if summary['validation']['passed'] else 'FAILED'}."
    log_entry("calls", f"Call {session.call_id} ({session.mode}, {len(session.turns)} turns, ended: {reason})",
              md_table(rows) + check, files)
    return summary
