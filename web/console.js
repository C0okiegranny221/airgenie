/* AirGenie operations console: one tab per department with its waiting callers, calls in progress and tickets;
   passenger records that change live while AirGenie works; answer a caller in the browser. Protocol: ops/console.py.
   Everything that comes from a caller is written with textContent, never as HTML. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const params = new URLSearchParams(location.hash.slice(1));
  const store = { get: (k, d) => { try { return localStorage.getItem(k) ?? d; } catch (_) { return d; } },
                  set: (k, v) => { try { localStorage.setItem(k, v); } catch (_) {} } };

  let key = params.get("k") || sessionStorage.getItem("ag-console-key") || "";
  let tab = params.get("d") || store.get("ag-tab", "refunds");
  let filter = "all";
  let ws = null, retry = 0, ctx = null, live = null, liveId = null, liveTimer = null, muted = false;
  const S = { departments: [], transfers: new Map(), calls: new Map(), tickets: new Map(), records: new Map(), agents: {} };
  let duty = new Set(JSON.parse(store.get("ag-duty", "null") || "null") || ["refunds", "baggage", "booking_changes", "special_assistance"]);
  // Extra call languages this agent speaks (agent/languages.py; English and Hindi go without saying). A waiting caller
  // in one of them alerts these agents at once, and everyone else after SPEAKER_FIRST_MS unless nobody speaks it.
  let speaks = new Set(JSON.parse(store.get("ag-speaks", "null") || "null") || []);
  const SPEAKER_FIRST_MS = 15000;

  const els = { name: $("me-name"), conn: $("conn"), keyForm: $("key-form"), keyInput: $("key-input"), board: $("board"),
    tabs: $("tabs"), panel: $("panel"), title: $("panel-title"), duty: $("duty"), dutyEn: $("duty-en"),
    queue: $("queue"), calls: $("calls"), tickets: $("tickets"), records: $("records"), reset: $("reset"),
    live: $("live"), liveBrief: $("live-brief"), liveTimer: $("live-timer"), mute: $("mute"), muteHi: $("mute-hi"),
    muteEn: $("mute-en"), end: $("end"), speaksBtn: $("speaks-btn"), speaksMenu: $("speaks-menu") };
  els.name.value = store.get("ag-name", "");

  /* ---------- small helpers ---------- */
  function el(tag, text, cls) { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; }
  function icon(name) { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("aria-hidden", "true");
    const u = document.createElementNS("http://www.w3.org/2000/svg", "use"); u.setAttribute("href", `#i-${name}`); s.appendChild(u); return s; }
  const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.max(0, s) % 60).padStart(2, "0")}`;
  function ago(iso) {
    const s = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
    return s < 45 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago`
      : new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  }
  const deptName = (id) => (S.departments.find((d) => d.id === id) || { en: id }).en;
  const LANG_NAMES = { hinglish: "Hindi / Hinglish", spanish: "Spanish", french: "French", italian: "Italian",
                      portuguese: "Portuguese (BR)", kannada: "Kannada", gujarati: "Gujarati", malayalam: "Malayalam",
                      marathi: "Marathi", punjabi: "Punjabi", urdu: "Urdu" };
  const langName = (l) => LANG_NAMES[l] || "English";
  function tag(text, kind) { return el("span", text, `tag tag--${kind}`); }

  /* ---------- connection ---------- */
  function connect() {
    if (!key) { els.keyForm.hidden = false; els.board.hidden = true; return; }
    els.keyForm.hidden = true;
    setConn("connecting", "Connecting…");
    const sock = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/console`);
    ws = sock; sock.binaryType = "arraybuffer";
    sock.onopen = () => sock.send(JSON.stringify({ type: "hello", key, name: els.name.value.trim() || "Agent", departments: [...duty], languages: [...speaks] }));
    sock.onmessage = (e) => (typeof e.data === "string" ? onMessage(JSON.parse(e.data)) : live && live.play(e.data));
    sock.onclose = () => {
      if (ws !== sock) return;
      ws = null; stopLive();
      if (els.keyForm.hidden === false) return;
      setConn("off", "Offline, reconnecting…");
      setTimeout(connect, Math.min(10000, 1000 * 2 ** retry++));
    };
  }
  function send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }
  function setConn(state, text) { els.conn.dataset.state = state; els.conn.textContent = text; }

  function onMessage(m) {
    switch (m.type) {
      case "invalid":
        sessionStorage.removeItem("ag-console-key"); key = ""; ws.onclose = null; ws.close(); ws = null;
        els.keyForm.hidden = false; els.board.hidden = true; setConn("off", "Key needed");
        return;
      case "snapshot":
        retry = 0; sessionStorage.setItem("ag-console-key", key);
        setConn("on", "Connected");
        S.departments = m.departments; S.agents = m.agents;
        S.transfers = new Map(m.transfers.map((t) => [t.call_id, t]));
        S.calls = new Map(m.calls.map((c) => [c.call_id, c]));
        S.tickets = new Map(m.tickets.map((t) => [t.id, t]));
        S.records = new Map(m.records.map((r) => [r.pnr, r]));
        if (!S.departments.some((d) => d.id === tab)) tab = S.departments[0].id;
        els.board.hidden = false;
        renderAll();
        return;
      case "transfer": {
        const isNew = !S.transfers.has(m.call_id) || S.transfers.get(m.call_id).department !== m.department;
        S.transfers.set(m.call_id, m);
        if (isNew && m.status === "ringing" && duty.has(m.department)) alertWhenMine(m);
        if (liveId === m.call_id) renderLiveBrief(m);
        break;
      }
      case "transfer_gone": S.transfers.delete(m.call_id); break;
      case "call": S.calls.set(m.call_id, m); break;
      case "call_gone": S.calls.delete(m.call_id); break;
      case "ticket": S.tickets.set(m.id, m); flash(`t-${m.id}`); break;
      case "record": S.records.set(m.pnr, m); renderRecords(); flash(`r-${m.pnr}`); return;
      case "agents": S.agents = m.on_duty; break;
      case "live": goLive(m.call_id); break;
      case "ended": if (m.call_id === liveId) endedLive(m.reason); break;
      case "notice": toast(m.message); return;
    }
    renderAll();
  }

  /* ---------- rendering ---------- */
  function counts(dept) {
    const waiting = [...S.transfers.values()].filter((t) => t.department === dept && t.status === "ringing").length;
    const open = [...S.tickets.values()].filter((t) => t.department === dept && t.status === "open").length;
    return { waiting, open };
  }

  function renderTabs() {
    els.tabs.replaceChildren(...S.departments.map((d) => {
      const b = el("button", null, "tab"); b.type = "button"; b.setAttribute("role", "tab"); b.id = `tab-${d.id}`;
      b.setAttribute("aria-selected", String(d.id === tab)); b.tabIndex = d.id === tab ? 0 : -1;
      b.setAttribute("aria-controls", "panel");
      const lab = el("span", null, "tab__label"); lab.append(el("span", d.hi), el("span", d.en)); lab.firstChild.lang = "hi";
      b.appendChild(lab);
      const c = counts(d.id), badges = el("span", null, "tab__badges");
      if (c.waiting) badges.appendChild(el("span", `${c.waiting} waiting`, "badge badge--live"));
      if (c.open) badges.appendChild(el("span", `${c.open} open`, "badge"));
      if (!duty.has(d.id)) badges.appendChild(el("span", "off duty", "badge badge--off"));
      b.appendChild(badges);
      b.addEventListener("click", () => selectTab(d.id));
      return b;
    }));
    els.panel.setAttribute("aria-labelledby", `tab-${tab}`);
  }

  function selectTab(id) { tab = id; store.set("ag-tab", id); history.replaceState(null, "", `#k=${encodeURIComponent(key)}&d=${id}`); renderAll(); }
  els.tabs.addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const ids = S.departments.map((d) => d.id), i = ids.indexOf(tab);
    selectTab(ids[(i + (e.key === "ArrowRight" ? 1 : ids.length - 1)) % ids.length]);
    $(`tab-${tab}`).focus();
  });

  function briefBlock(b, opts = {}) {
    const box = el("div", null, "brief");
    const meta = el("p", null, "brief__meta");
    meta.append(el("span", b.language_name || langName(b.language)));
    if (b.elderly) meta.append(tag("Elderly mode: speak slowly", "warn"));
    if (b.escalated) meta.append(tag("Upset caller: acknowledge it first", "live"));
    box.appendChild(meta);
    const facts = Object.entries(b.details || {});
    if (facts.length) {
      const dl = el("dl", null, "brief__facts");
      const names = { pnr: "PNR", flight: "Flight", flight_status: "Status", route_type: "Route", payment_mode: "Paid by", delay_hours: "Delay (h)" };
      facts.forEach(([k, v]) => dl.append(el("dt", names[k] || k), el("dd", String(v).replace(/_/g, " "))));
      box.appendChild(dl);
    }
    const s = b.summary;
    if (s) {
      box.appendChild(el("p", s.narrative, "brief__narrative"));
      [["What was asked", (s.asked || []).map((x) => `${x.q} → ${x.a}`)], ["Still needs", s.unresolved], ["Next steps", s.next_steps]]
        .forEach(([title, items]) => {
          if (!items || !items.length) return;
          const d = el("div", null, "brief__list"); d.appendChild(el("h4", title));
          const ul = el("ul"); items.forEach((t) => ul.appendChild(el("li", t))); d.appendChild(ul); box.appendChild(d);
        });
      if (s.sentiment) box.appendChild(el("p", `Mood: ${s.sentiment}`, "brief__mood"));
      if ((s.in_english || []).length) {   // a call in another language, translated with the summary
        const d = el("div", null, "brief__english"); d.appendChild(el("h4", "The conversation in English"));
        const ol = el("ol", null, "brief__turns");
        s.in_english.forEach((t) => {
          const li = el("li"); li.append(el("b", "Caller"), el("span", t.caller), el("b", "AirGenie"), el("span", t.airgenie)); ol.appendChild(li);
        });
        d.appendChild(ol); box.appendChild(d);
      }
    } else if (opts.turns !== false && (b.turns || []).length) {
      if (opts.pending) box.appendChild(el("p", "Summary of the call so far is on its way…", "brief__pending"));
      const ol = el("ol", null, "brief__turns");
      b.turns.slice(-3).forEach((t) => {
        const li = el("li"); li.append(el("b", "Caller"), el("span", t.caller), el("b", "AirGenie"), el("span", t.airgenie)); ol.appendChild(li);
      });
      box.appendChild(ol);
    } else if (!(b.turns || []).length) {
      box.appendChild(el("p", "The caller asked for a person straight away.", "brief__pending"));
    }
    return box;
  }

  function moveSelect(t) {
    const sel = el("select", null, "move"); sel.setAttribute("aria-label", "Send to another department");
    sel.appendChild(new Option("Move to…", ""));
    S.departments.filter((d) => d.id !== t.department).forEach((d) => sel.appendChild(new Option(d.en, d.id)));
    sel.addEventListener("change", () => { if (sel.value) send({ type: "move", call_id: t.call_id, department: sel.value }); });
    return sel;
  }

  function renderQueue() {
    const items = [...S.transfers.values()].filter((t) => t.department === tab).sort((a, b) => a.since - b.since);
    if (!items.length) {
      els.queue.replaceChildren(el("li", S.agents[tab] ? "Nobody is waiting." : "Nobody is waiting. No one is on duty here, so callers are offered a callback straight away.", "empty"));
      return;
    }
    els.queue.replaceChildren(...items.map((t) => {
      const li = el("li", null, `card card--${t.status}`); li.id = `q-${t.call_id}`;
      const head = el("div", null, "card__head");
      const title = el("p", null, "card__title");
      title.append(icon(t.status === "live" ? "person" : "phone"),
        el("span", t.status === "live" ? `Talking to ${t.agent}` : "Waiting for a person"));
      const timer = el("span", "", "card__timer"); timer.dataset.since = t.since; timer.dataset.wait = t.wait_s; timer.dataset.status = t.status;
      head.append(title, timer);
      li.appendChild(head);
      li.appendChild(el("p", `Routed here: ${t.why}`, "card__why"));
      if (t.speakers !== null && t.speakers !== undefined) li.appendChild(languageNote(t));
      li.appendChild(briefBlock(t.briefing, { pending: !t.briefing.summary }));
      const actions = el("div", null, "card__actions");
      if (t.status === "ringing") {
        const answer = el("button", null, "plate plate--go plate--small"); answer.type = "button";
        const lab = el("span", null, "plate__label"); lab.append(el("span", "कॉल उठाएँ"), el("span", "Answer")); lab.firstChild.lang = "hi";
        answer.append(icon("phone"), lab);
        answer.disabled = !!liveId;
        answer.addEventListener("click", () => answerCall(t.call_id, answer));
        actions.appendChild(answer);
      }
      actions.appendChild(moveSelect(t));
      li.appendChild(actions);
      return li;
    }));
    tick();
  }

  function renderCalls() {
    const items = [...S.calls.values()].filter((c) => c.department === tab && !S.transfers.has(c.call_id))
      .sort((a, b) => Number(!!b.escalated) - Number(!!a.escalated));   // upset callers first
    if (!items.length) { els.calls.replaceChildren(el("li", "No calls on this topic right now.", "empty")); return; }
    els.calls.replaceChildren(...items.map((c) => {
      const li = el("li", null, "call");
      const top = el("p", null, "call__top");
      top.append(el("span", `${langName(c.language)} · ${c.turns} ${c.turns === 1 ? "question" : "questions"}`));
      if (c.pnr) top.append(tag(`PNR ${c.pnr}`, "plain"));
      if (c.elderly) top.append(tag("Elderly mode", "warn"));
      if (c.escalated) top.append(tag("Upset caller: offered a person", "live"));
      else if (c.upset) top.append(tag("Sounds frustrated", "warn"));
      li.append(top, el("p", c.last_caller ? `“${c.last_caller}”` : "Just started", "call__said"), el("p", `Routed: ${c.why}`, "call__why"));
      return li;
    }));
  }

  const KIND = { self_service: ["Done by AirGenie", "go"], request: ["Request", "warn"], handover: ["Handover", "plain"],
                 callback: ["Callback", "live"], call_summary: ["Call summary", "plain"] };

  function renderTickets() {
    document.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", String(c.dataset.filter === filter)));
    let items = [...S.tickets.values()].filter((t) => t.department === tab);
    if (filter === "open") items = items.filter((t) => t.status === "open");
    if (filter === "auto") items = items.filter((t) => t.kind === "self_service");
    items.sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1));
    if (!items.length) {
      els.tickets.replaceChildren(el("li", filter === "open" ? "Nothing needs a person here." : "No tickets yet.", "empty"));
      return;
    }
    els.tickets.replaceChildren(...items.slice(0, 60).map((t) => {
      const li = el("li", null, `tix__item tix__item--${t.status}`); li.id = `t-${t.id}`;
      const top = el("p", null, "tix__top");
      const [k, kc] = KIND[t.kind] || [t.kind, "plain"];
      top.append(tag(k, kc));
      if (t.status === "done" && t.kind !== "self_service") top.append(tag("Done", "go"));
      if (t.status === "closed") top.append(tag("Closed", "off"));
      if (t.elderly) top.append(tag("Elderly", "warn"));
      if (t.pnr) top.append(tag(`PNR ${t.pnr}`, "plain"));
      top.append(el("span", ago(t.updated_at), "tix__when"));
      li.append(top, el("p", t.title, "tix__title"));
      if (t.phone) {
        const a = el("a", `Call ${t.phone}`, "tix__phone"); a.href = `tel:${t.phone}`; li.appendChild(a);
      }
      if (t.detail) li.appendChild(el("p", t.detail, "tix__detail"));
      if (t.summary) {
        const s = t.summary, d = el("details", null, "tix__more"); d.appendChild(el("summary", "Call notes"));
        if (s.narrative) d.appendChild(el("p", s.narrative));
        (s.unresolved || []).forEach((u) => d.appendChild(el("p", `Still needs: ${u}`)));
        (s.next_steps || []).forEach((u) => d.appendChild(el("p", `Next: ${u}`)));
        li.appendChild(d);
      }
      (t.notes || []).slice(-2).forEach((n) => li.appendChild(el("p", `${n.text} · ${ago(n.at)}`, "tix__note")));
      const actions = el("div", null, "tix__actions");
      const btn = (label, status) => { const b = el("button", label, "tix__btn"); b.type = "button";
        b.addEventListener("click", () => send({ type: "ticket", id: t.id, status })); return b; };
      if (t.status === "open") actions.appendChild(btn(t.kind === "callback" ? "Mark called back" : "Mark done", "done"));
      else if (t.kind !== "self_service") actions.appendChild(btn("Reopen", "open"));
      if (actions.childNodes.length) li.appendChild(actions);
      return li;
    }));
  }

  function renderRecords() {
    els.records.replaceChildren(...[...S.records.values()].map((r) => {
      const li = el("li", null, "rec"); li.id = `r-${r.pnr}`;
      const head = el("p", null, "rec__head"); head.append(el("b", r.pnr), el("span", r.flight), tag(r.status.replace(/_/g, " "), r.status === "on_time" ? "go" : "warn"));
      li.append(head, el("p", r.passengers.join(", "), "rec__who"));
      const c = r.changes || {}, dl = el("dl", null, "rec__changes");
      (c.special_assistance || []).forEach((a) => dl.append(el("dt", "Assistance"), el("dd", `${a.type.replace(/_/g, " ")} · ${a.passenger}`)));
      if (c.contact) Object.entries(c.contact).forEach(([k, v]) => dl.append(el("dt", k === "phone" ? "Phone" : "Email"), el("dd", v)));
      if (c.refund) dl.append(el("dt", "Refund"), el("dd", c.refund.status + (c.refund.expected ? ` · ${c.refund.expected}` : "")));
      if (dl.childNodes.length) li.appendChild(dl); else li.appendChild(el("p", "No changes", "rec__none"));
      const h = (c.history || []).slice(-2).reverse();
      if (h.length) { const ol = el("ol", null, "rec__hist"); h.forEach((x) => ol.appendChild(el("li", `${x.change} · ${x.by}, ${ago(x.at)}`))); li.appendChild(ol); }
      return li;
    }));
  }

  function renderAll() {
    if (!S.departments.length) return;
    renderTabs();
    const d = S.departments.find((x) => x.id === tab);
    els.title.replaceChildren(el("span", d.hi), el("span", d.en)); els.title.firstChild.lang = "hi";
    els.duty.setAttribute("aria-pressed", String(duty.has(tab)));
    els.dutyEn.textContent = duty.has(tab) ? `Taking ${d.en} calls` : `Not taking ${d.en} calls`;
    renderQueue(); renderCalls(); renderTickets(); renderRecords();
    const waiting = [...S.transfers.values()].filter((t) => t.status === "ringing" && duty.has(t.department)).length;
    document.title = waiting ? `(${waiting}) AirGenie console` : "AirGenie operations console";
  }

  function flash(id) { requestAnimationFrame(() => { const e = $(id); if (e) { e.classList.remove("is-new"); void e.offsetWidth; e.classList.add("is-new"); } }); }

  function toast(text) {
    const t = el("p", text, "toast"); t.setAttribute("role", "status"); document.body.appendChild(t);
    setTimeout(() => t.remove(), 4000);
  }

  function tick() {
    const now = Date.now() / 1000;
    document.querySelectorAll(".card__timer").forEach((e) => {
      const waited = Math.round(now - Number(e.dataset.since));
      e.textContent = e.dataset.status === "ringing" ? `${mmss(Math.max(0, Number(e.dataset.wait) - waited))} left` : "";
    });
  }
  setInterval(tick, 1000);
  setInterval(() => { if (S.departments.length) renderTickets(); }, 60000);  // refresh "x min ago"

  /* ---------- callers in other languages ---------- */
  function languageNote(t) {
    const p = el("p", null, "brief__meta");
    p.append(tag(`Caller speaks ${t.language_name}`, "plain"));
    if (speaks.has(t.language)) p.append(tag("You speak it", "go"));
    else if (t.speakers > 0) p.append(el("span", `${t.speakers} ${t.speakers === 1 ? "agent" : "agents"} on duty here ${t.speakers === 1 ? "speaks" : "speak"} it; they're alerted first`));
    else p.append(tag(`No ${t.language_name} speaker on duty: use the English version below`, "warn"));
    return p;
  }

  /** A caller in another language alerts the agents who speak it at once, everyone else a little later. */
  function alertWhenMine(t) {
    if (t.speakers === null || t.speakers === undefined || speaks.has(t.language) || !t.speakers) return alertRing(t);
    setTimeout(() => {
      const now = S.transfers.get(t.call_id);
      if (now && now.status === "ringing" && duty.has(now.department)) alertRing(now);
    }, SPEAKER_FIRST_MS);
  }

  function renderSpeaks() {
    els.speaksMenu.querySelectorAll("input").forEach((i) => { i.checked = speaks.has(i.value); });
    const names = [...els.speaksMenu.querySelectorAll("input:checked")].map((i) => i.parentElement.textContent.trim());
    els.speaksBtn.textContent = `I speak: ${["English", "Hindi", ...names].join(", ")}`;
  }
  els.speaksMenu.addEventListener("change", () => {
    speaks = new Set([...els.speaksMenu.querySelectorAll("input:checked")].map((i) => i.value));
    store.set("ag-speaks", JSON.stringify([...speaks]));
    send({ type: "languages", languages: [...speaks] }); renderSpeaks(); renderAll();
  });
  renderSpeaks();

  /* ---------- ringing alert ---------- */
  function alertRing(t) {
    toast(`${deptName(t.department)}: a caller is waiting for a person.`);
    if (navigator.vibrate) navigator.vibrate([300, 150, 300]);
    if (!ctx || ctx.state !== "running") return;   // needs a tap on the page first (browser autoplay rules)
    const at = ctx.currentTime + 0.02;
    [0, 0.25].forEach((off) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = 880; g.gain.setValueAtTime(0.0001, at + off);
      g.gain.exponentialRampToValueAtTime(0.15, at + off + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, at + off + 0.2);
      o.connect(g); g.connect(ctx.destination); o.start(at + off); o.stop(at + off + 0.22);
    });
  }
  function audio() { ctx = ctx || new (window.AudioContext || window.webkitAudioContext)(); if (ctx.state === "suspended") ctx.resume(); return ctx; }
  document.addEventListener("pointerdown", audio, { once: true });

  /* ---------- answering ---------- */
  async function answerCall(callId, button) {
    button.disabled = true;
    try {
      live = window.LiveAudio.create({ context: audio(), onFrame: (b) => { if (ws && ws.readyState === 1) ws.send(b); } });
      await live.startMic();   // ask for the mic before answering, so the caller never hears silence
    } catch (err) {
      if (live) { live.close(); live = null; }
      button.disabled = false;
      toast("Allow microphone access for this page, then tap Answer again.");
      return;
    }
    send({ type: "answer", call_id: callId });
  }

  function goLive(callId) {
    liveId = callId;
    const t = S.transfers.get(callId);
    els.live.hidden = false;
    if (t) renderLiveBrief(t);
    const started = Date.now();
    els.liveTimer.textContent = "0:00";
    clearInterval(liveTimer);
    liveTimer = setInterval(() => { els.liveTimer.textContent = mmss(Math.round((Date.now() - started) / 1000)); }, 1000);
    els.live.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  function renderLiveBrief(t) {
    els.liveBrief.replaceChildren(el("p", `${deptName(t.department)} · call ${t.call_id}`, "live__meta"), briefBlock(t.briefing));
  }
  function stopLive() {
    clearInterval(liveTimer); liveTimer = null;
    if (live) { live.close(); live = null; }
    liveId = null; els.live.hidden = true;
    muted = false; setMuteLabel();
  }
  function endedLive(reason) {
    const why = { "caller ended": "The caller went back to AirGenie.", "caller hung up": "The caller hung up.",
      "caller left": "The caller closed the page.", "time limit": "The call reached its time limit.", "agent ended": "You ended the call." }[reason] || "The call has ended.";
    stopLive(); toast(why); renderAll();
  }
  function setMuteLabel() {
    els.mute.setAttribute("aria-pressed", String(muted));
    els.muteHi.textContent = muted ? "अनम्यूट करें" : "म्यूट करें"; els.muteEn.textContent = muted ? "Unmute" : "Mute";
  }

  /* ---------- controls ---------- */
  els.mute.addEventListener("click", () => { muted = !muted; if (live) live.setMuted(muted); setMuteLabel(); });
  els.end.addEventListener("click", () => send({ type: "end" }));
  els.duty.addEventListener("click", () => {
    duty.has(tab) ? duty.delete(tab) : duty.add(tab);
    store.set("ag-duty", JSON.stringify([...duty]));
    send({ type: "duty", departments: [...duty] }); renderAll();
  });
  document.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => { filter = c.dataset.filter; renderTickets(); }));
  els.reset.addEventListener("click", () => {
    if (confirm("Undo every change AirGenie made to the five demo bookings?")) send({ type: "reset_records" });
  });
  els.name.addEventListener("change", () => {
    store.set("ag-name", els.name.value.trim());
    if (ws && !liveId) { ws.onclose = null; ws.close(); ws = null; connect(); }
  });
  els.keyForm.addEventListener("submit", (e) => {
    e.preventDefault(); key = els.keyInput.value.trim(); if (!key) return;
    history.replaceState(null, "", `#k=${encodeURIComponent(key)}&d=${tab}`); connect();
  });

  connect();
})();
