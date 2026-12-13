"""State of the operations console, shared by every open console tab (one WebSocket per agent at /ws/console).

- agents:    connected consoles. Each is on duty for some departments and handles at most one live transfer.
- transfers: callers waiting for, or talking to, a person, by call id. Several can wait in one department at once.
- calls:     calls in progress with AirGenie, and the department each one is routed to right now.

Tickets and passenger records live in ops/tickets.py and ops/records.py; their changes arrive through ops.events
(from worker threads) and are pushed to every console here, on the event loop.

Console protocol (JSON text frames, plus binary PCM frames while live):
  console -> server  {"type": "hello", "key", "name", "departments"?, "languages"?}   first frame; a wrong key closes it
                     {"type": "duty", "departments": [...]}      which departments this agent takes calls for
                     {"type": "languages", "languages": [...]}   the extra call languages this agent speaks
                                                                 (agent/languages.py; everyone speaks English/Hindi)
                     {"type": "answer", "call_id"}               take a ringing transfer
                     {"type": "end"}                             end the live transfer (caller goes back to AirGenie)
                     {"type": "move", "call_id", "department"}   send a waiting/live transfer to another department
                     {"type": "ticket", "id", "status", "note"?} close / reopen a ticket, or add a note
                     {"type": "reset_records"}                   undo every change to the demo bookings
  server -> console  {"type": "snapshot", departments, transfers, calls, tickets, records, agents}
                     {"type": "transfer", ...} | {"type": "transfer_gone", "call_id", "reason"}
                     {"type": "call", ...} | {"type": "call_gone", "call_id"}
                     {"type": "ticket", ...} | {"type": "record", ...} | {"type": "agents", "on_duty"}
                     {"type": "live", "call_id", "max_s"} | {"type": "ended", "call_id", "reason"}   (to the agent)
"""
import asyncio
import json
import time

from ops import departments, events, records, tickets


class Agent:
    def __init__(self, ws, name: str):
        self.ws, self.name = ws, (name or "Agent").strip()[:40] or "Agent"
        self.on_duty: set[str] = set(departments.DEPARTMENTS)
        self.languages: set[str] = set()  # extra call languages this agent speaks, besides English and Hindi
        self.transfer: "Transfer | None" = None
        self.loop = asyncio.get_running_loop()  # the loop that owns this agent's socket
        # One queue and one writer per socket: frames go out one at a time and in order. (One task per frame let
        # sends overlap and arrive out of order under load, e.g. "call" after "call_gone" left a dead call shown.)
        self.outbox: asyncio.Queue[str] = asyncio.Queue()
        self.writer = self.loop.create_task(self._write())

    async def _write(self) -> None:
        while True:
            text = await self.outbox.get()
            try:
                await self.ws.send_text(text)
            except Exception:
                pass

    def close(self) -> None:
        self.writer.cancel()

    def post(self, text: str) -> None:
        """Queue a text frame from any thread or loop; the agent's writer sends it on its own loop, in order."""
        if self.loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            self.outbox.put_nowait(text)
        else:
            self.loop.call_soon_threadsafe(self.outbox.put_nowait, text)

    async def send(self, kind: str, **payload) -> None:
        """Same queue as broadcasts, so this agent's messages keep their order."""
        self.post(json.dumps({"type": kind, **payload}, ensure_ascii=False))


class Transfer:
    def __init__(self, call, department: str, why: str):
        self.call, self.department, self.why = call, department, why
        self.status, self.since, self.answered_at = "ringing", time.time(), None
        self.agent: Agent | None = None
        self.summary: dict | None = None
        self.ticket_id: str | None = None
        self.telegram: dict[str, int] = {}  # department -> message id of its briefing


class Hub:
    def __init__(self):
        self.agents: set[Agent] = set()
        self.transfers: dict[str, Transfer] = {}
        self.calls: dict[str, dict] = {}

    # ---- ticket and record changes, possibly from worker threads (tool calls during a turn) ----
    def attach(self) -> None:
        events.subscribe(self._on_event)

    def detach(self) -> None:
        events.unsubscribe(self._on_event)

    def _on_event(self, kind: str, payload: dict) -> None:
        text = json.dumps({"type": kind, **payload}, ensure_ascii=False)
        for a in list(self.agents):
            a.post(text)

    # ---- views ----
    def on_duty(self) -> dict[str, int]:
        return {d: sum(d in a.on_duty for a in self.agents) for d in departments.DEPARTMENTS}

    def can_answer(self, department: str) -> bool:
        return any(department in a.on_duty for a in self.agents)

    def speakers(self, department: str, language: str) -> int | None:
        """How many agents on duty for this department speak the caller's extra language (None: English or Hindi,
        which every agent speaks). The console uses it to alert those agents first."""
        from agent import languages

        if not languages.get(language):
            return None
        return sum(department in a.on_duty and language in a.languages for a in self.agents)

    def transfer_view(self, t: Transfer) -> dict:
        import handoff

        s = t.call.session
        from agent import languages

        return {"call_id": s.call_id, "department": t.department, "why": t.why, "status": t.status,
                "since": t.since, "wait_s": handoff.RING_TIMEOUT_S, "agent": t.agent.name if t.agent else None,
                "language": s.language, "language_name": languages.english_name(s.language),
                "speakers": self.speakers(t.department, s.language),
                "briefing": handoff.briefing_data(s, t.summary)}

    def snapshot(self) -> dict:
        return {"departments": [{"id": d, **names} for d, names in departments.DEPARTMENTS.items()],
                "transfers": [self.transfer_view(t) for t in self.transfers.values()],
                "calls": list(self.calls.values()), "tickets": tickets.all_tickets(),
                "records": records.all_views(), "agents": self.on_duty()}

    # ---- sending ----
    async def broadcast(self, msg: dict) -> None:
        text = json.dumps(msg, ensure_ascii=False)
        for a in list(self.agents):
            a.post(text)

    async def push_transfer(self, t: Transfer) -> None:
        await self.broadcast({"type": "transfer", **self.transfer_view(t)})

    async def push_agents(self) -> None:
        await self.broadcast({"type": "agents", "on_duty": self.on_duty()})
        for t in list(self.transfers.values()):  # who speaks a waiting caller's language may have changed
            await self.push_transfer(t)

    async def update_call(self, session, department: str, why: str, last_caller: str = "") -> None:
        info = {"call_id": session.call_id, "department": department, "why": why, "language": session.language,
                "elderly": session.elderly, "turns": len(session.turns), "pnr": session.caller_details.get("pnr"),
                "upset": bool(getattr(session, "mood_score", 0)), "escalated": getattr(session, "escalated", False),
                "started_at": session.started_at, "last_caller": last_caller[:160]}
        self.calls[session.call_id] = info
        await self.broadcast({"type": "call", **info})

    async def end_call(self, call_id: str) -> None:
        if self.calls.pop(call_id, None) is not None:
            await self.broadcast({"type": "call_gone", "call_id": call_id})
