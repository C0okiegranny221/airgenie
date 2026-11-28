/* AirGenie support desk: join a transfer from the Telegram link (rep.html#t=<one-time token>), answer, talk. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const els = {
    signal: $("signal"), hi: $("signal-hi"), en: $("signal-en"),
    answer: $("answer"), answerEn: $("answer-en"), mute: $("mute"), muteHi: $("mute-hi"), muteEn: $("mute-en"), end: $("end"),
    brief: $("brief"), meta: $("brief-meta"), facts: $("brief-facts"), turns: $("brief-turns"), summary: $("brief-summary"),
  };
  const token = new URLSearchParams(location.hash.slice(1)).get("t");
  let ws = null, ctx = null, live = null, waitTimer = null, callTimer = null, muted = false;

  function sign(state, hi, en, glyph) {
    els.signal.dataset.state = state; els.hi.textContent = hi; els.en.textContent = en;
    els.signal.querySelector("use").setAttribute("href", `#i-${glyph}`);
  }
  function timer(text) {
    let t = els.signal.querySelector(".signal__timer");
    if (!t) { t = document.createElement("span"); t.className = "signal__timer"; els.signal.appendChild(t); }
    t.textContent = text;
  }
  const mmss = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

  function finish(hi, en) {
    clearInterval(waitTimer); clearInterval(callTimer);
    if (live) { live.close(); live = null; }
    els.answer.hidden = els.mute.hidden = els.end.hidden = true;
    const t = els.signal.querySelector(".signal__timer"); if (t) t.remove();
    sign("offline", hi, en, "hang");
  }

  function showBriefing(b) {
    els.brief.hidden = false;
    els.meta.textContent = `Call ${b.call_id} · speaks ${b.language === "hinglish" ? "Hindi / Hinglish" : "English"}`;
    els.facts.innerHTML = "";
    const names = { pnr: "PNR", flight: "Flight", flight_status: "Status", route_type: "Route", payment_mode: "Paid by", delay_hours: "Delay (h)" };
    Object.entries(b.details || {}).forEach(([k, v]) => {
      const dt = document.createElement("dt"); dt.textContent = names[k] || k;
      const dd = document.createElement("dd"); dd.textContent = String(v).replace(/_/g, " ");
      els.facts.append(dt, dd);
    });
    els.turns.innerHTML = "";
    if (!b.turns || !b.turns.length) {
      const li = document.createElement("li"); li.className = "brief__empty"; li.textContent = "The caller asked for a person straight away.";
      els.turns.appendChild(li);
    }
    (b.turns || []).forEach((t) => {
      const li = document.createElement("li");
      li.innerHTML = "<b>Caller</b><span></span><b>AirGenie</b><span></span>";
      const spans = li.querySelectorAll("span");
      spans[0].textContent = t.caller; spans[1].textContent = t.airgenie;
      els.turns.appendChild(li);
    });
  }

  function el(tag, text, cls) { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; }

  function section(title, items) {
    if (!items || !items.length) return null;
    const box = el("div"); box.appendChild(el("h2", title));
    const ul = el("ul"); items.forEach((t) => ul.appendChild(el("li", t))); box.appendChild(ul);
    return box;
  }

  // The summary of the call so far: arrives with the briefing, or a few seconds later as its own message.
  function showSummary(s, pending) {
    els.summary.innerHTML = "";
    if (!s) {
      if (pending) els.summary.appendChild(el("p", "Summary of the call so far is on its way…", "brief__pending"));
      return;
    }
    const so = el("div"); so.appendChild(el("h2", "So far")); so.appendChild(el("p", s.narrative)); els.summary.appendChild(so);
    [section("What was asked", (s.asked || []).map((x) => `${x.q} → ${x.a}`)),
     section("Unresolved", s.unresolved), section("Next steps", s.next_steps)].forEach((b) => b && els.summary.appendChild(b));
    if (s.sentiment) {
      const box = el("div"); box.appendChild(el("h2", "Sentiment")); box.appendChild(el("span", s.sentiment, "brief__sentiment"));
      els.summary.appendChild(box);
    }
    els.turns.hidden = true;   // the summary replaces the raw last exchanges
  }

  function onMessage(m) {
    if (m.type === "summary") { showSummary(m, false); return; }
    if (m.type === "invalid") { finish("लिंक पुराना है", m.message); return; }
    if (m.type === "briefing") {
      showBriefing(m);
      showSummary(m.summary, (m.turns || []).length > 0);
      sign("idle", "कॉल आ रही है", "A caller is waiting. Tap Answer.", "phone");
      els.answer.hidden = false;
      let left = m.wait_left_s;
      timer(mmss(left));
      waitTimer = setInterval(() => { left = Math.max(0, left - 1); timer(mmss(left)); }, 1000);
      if (navigator.vibrate) navigator.vibrate([300, 150, 300]);
    }
    if (m.type === "live") {
      clearInterval(waitTimer);
      sign("person", "कॉल चल रही है", "You're on the line with the caller.", "person");
      els.answer.hidden = true; els.mute.hidden = false; els.end.hidden = false;
      const started = Date.now();
      timer("0:00");
      callTimer = setInterval(() => timer(mmss(Math.round((Date.now() - started) / 1000))), 1000);
    }
    if (m.type === "ended") {
      const why = { "caller ended": "The caller went back to AirGenie.", "caller hung up": "The caller hung up.",
        "caller left": "The caller closed the page.", "no answer": "The caller waited too long and went back to AirGenie.",
        "time limit": "The call reached its time limit.", "rep ended": "You ended the call." }[m.reason] || "The call has ended.";
      finish("कॉल खत्म", `${why} You can close this page.`);
      if (ws) ws.close();
    }
  }

  async function answer() {
    els.answer.disabled = true; els.answerEn.textContent = "Connecting…";
    try {
      ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
      live = window.LiveAudio.create({ context: ctx, onFrame: (b) => { if (ws && ws.readyState === 1) ws.send(b); } });
      await live.startMic();   // ask for the mic before answering, so the caller never hears silence
    } catch (err) {
      els.answer.disabled = false; els.answerEn.textContent = "Answer";
      sign("recording", "माइक बंद है", "Allow microphone access for this page, then tap Answer again.", "mic");
      return;
    }
    ws.send(JSON.stringify({ type: "answer" }));
  }

  els.answer.addEventListener("click", answer);
  els.end.addEventListener("click", () => { if (ws) ws.send(JSON.stringify({ type: "end" })); });
  els.mute.addEventListener("click", () => {
    muted = !muted; if (live) live.setMuted(muted);
    els.mute.setAttribute("aria-pressed", String(muted));
    els.muteHi.textContent = muted ? "अनम्यूट करें" : "म्यूट करें"; els.muteEn.textContent = muted ? "Unmute" : "Mute";
  });

  if (!token) { finish("लिंक अधूरा है", "Open this page from the link in the Telegram message."); return; }
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/rep`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => ws.send(JSON.stringify({ type: "join", token }));
  ws.onmessage = (e) => (typeof e.data === "string" ? onMessage(JSON.parse(e.data)) : live && live.play(e.data));
  ws.onclose = () => { if (els.signal.dataset.state !== "offline") finish("लाइन कट गई", "The connection dropped. If the caller is still waiting, reopen the Telegram link."); };
})();
