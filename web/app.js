/* AirGenie browser call client: hands-free turns cut by Silero VAD in the page (push-to-talk if it can't load),
   WebSocket protocol (see server.py), queued playback. */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const els = {
    signal: $("signal"), signalHi: $("signal-hi"), signalEn: $("signal-en"),
    talk: $("talk"), talkHi: $("talk-hi"), talkEn: $("talk-en"), sendNow: $("send-now"),
    hangup: $("hangup"), form: $("type-form"), input: $("type-input"),
    turns: $("turns"), empty: $("turns-empty"),
    handoff: $("handoff"), handoffHi: $("handoff-hi"), handoffEn: $("handoff-en"),
    summary: $("summary"), summaryNarrative: $("summary-narrative"),
    waStatus: $("summary-wa-status"), waBody: $("summary-wa-body"), again: $("again"),
    liveStats: $("live-stats"),
    elderly: $("elderly"), repeat: $("repeat"), callbackInstead: $("callback-instead"),
    langRow: $("lang-row"), language: $("call-language"),
    callback: $("callback"), callbackTeam: $("callback-team"), callbackPhone: $("callback-phone"),
    callbackWhen: $("callback-when"), callbackNo: $("callback-no"),
    console: $("try"), agentBanner: $("console-agent"), agentName: $("console-agent-name"),
    agentBack: $("console-agent-back"), customTickets: $("custom-tickets"), customTicketsList: $("custom-tickets-list"),
    report: $("summary-report"), want: $("summary-want"), wantButton: $("want"), wantPanel: $("want-panel"),
  };

  const SIGNS = {
    offline: ["लाइन खाली है", "Line free. Start a call.", "phone"],
    connecting: ["लाइन जुड़ रही है", "Connecting. The first call can take a few seconds.", "dots"],
    idle: ["आपकी बारी", "Your turn. Tap to talk, or type.", "mic"],
    recording: ["बोलिए, सुन रहे हैं", "Listening. Tap again when you're done.", "mic"],
    transcribing: ["सुन लिया", "Turning your speech into text.", "dots"],
    thinking: ["जवाब ढूँढ रहे हैं", "Looking it up in the policies.", "dots"],
    speaking: ["एयरजीनी बोल रही है", "AirGenie is speaking. Tap to interrupt.", "speaker"],
    preparing: ["माइक तैयार हो रहा है", "Getting hands-free listening ready. A few seconds.", "dots"],
    listening: ["आपकी बारी, बोलिए", "Your turn. Just speak, or type.", "mic"],
    hearing: ["सुन रहे हैं", "Listening. Pause when you're done.", "mic"],
    muted: ["माइक बंद है", "Your mic is off. Tap to turn it on, or type.", "mic"],
    speaking_hands: ["एयरजीनी बोल रही है", "AirGenie is speaking. Start talking to interrupt.", "speaker"],
    speaking_muted: ["एयरजीनी बोल रही है", "AirGenie is speaking. Your mic is off.", "speaker"],
    summarising: ["सारांश बन रहा है", "Writing the call summary.", "dots"],
    ended: ["कॉल खत्म", "Call ended. Your summary is below.", "phone"],
    dropped: ["लाइन कट गई", "The line dropped. Start a new call.", "hang"],
    busy: ["सभी लाइनें व्यस्त हैं", "All demo lines are busy. Try again in a minute.", "hang"],
    unavailable: ["अभी उपलब्ध नहीं", "AirGenie can't take calls yet. See the notice.", "hang"],
    handoff_requesting: ["एजेंट से जोड़ रहे हैं", "Putting you through to the support team.", "person"],
    handoff_ringing: ["एजेंट को बुला रहे हैं", "Ringing the support team. Please hold.", "person"],
    handoff_live: ["एजेंट लाइन पर", "You're talking to a person from the support team.", "person"],
  };
  const SIGN_CLASS = { idle: "idle", recording: "recording", transcribing: "working", thinking: "working",
    preparing: "working", listening: "idle", hearing: "recording", muted: "idle", speaking_hands: "speaking", speaking_muted: "speaking",
    connecting: "working", summarising: "working", speaking: "speaking",
    handoff_requesting: "person", handoff_ringing: "person", handoff_live: "person" };

  let ws = null, ready = false, serverState = "offline", localState = null;
  let handoffState = null, live = null;   // handoffState: offered | requesting | ringing | live
  let pendingText = null, pendingMeta = null, dropAudio = false;
  let currentAgent = null, turnSentAt = 0, firstAudioAt = 0, firstDeltaAt = 0, heardTimes = [];
  let elderly = false, hasReply = false, callbackOpen = false;
  // The language menu only shows when this server can take an extra language (/api/health lists them), so an
  // older server still running behind these files never offers a choice it would ignore.
  let languagesOn = false;
  fetch("/api/health").then((r) => r.json()).then((h) => {
    const offered = new Set(h.languages || []);
    for (const o of els.language.options) if (o.value !== "auto" && !offered.has(o.value)) o.remove();
    languagesOn = els.language.options.length > 1;
    render();
  }).catch(() => {});
  // Between sending a turn and its transcript coming back, anything that arrives still belongs to the previous turn
  // (the caller talked over it): its text stays in its own row and its timings aren't pinned to the new turn.
  let awaitingTranscript = false;
  // A custom demo agent from "Build your own agent" (builder.js): {id, voice, language, name, business, tryLines}.
  // null means the call is with AirGenie.
  let custom = null;

  /* ---------------- UI helpers ---------------- */
  function icon(name) { return `<svg aria-hidden="true"><use href="#i-${name}"/></svg>`; }

  function render() {
    hands.sync();
    const playing = player.active();
    const inHandoff = ["requesting", "ringing", "live"].includes(handoffState);
    let state = inHandoff ? `handoff_${handoffState}` : (localState || serverState);
    if (!localState && playing && ["idle", "thinking"].includes(serverState)) state = "speaking";
    if (hands.on && state === "idle") state = hands.muted ? "muted" : "listening";
    if (hands.loading && state === "idle") state = "preparing";   // not push-to-talk while the VAD downloads
    const sign = hands.on && state === "speaking" ? (hands.muted ? "speaking_muted" : "speaking_hands") : state;
    let [hi, en, glyph] = SIGNS[sign] || SIGNS.idle;
    if (custom) {
      en = en.replace("AirGenie", custom.name || "The agent");
      hi = hi.replace("एयरजीनी बोल रही है", custom.voice === "male" ? "एजेंट बोल रहा है" : "एजेंट बोल रही है");
    }
    els.signal.dataset.state = SIGN_CLASS[sign] || "offline";
    els.signalHi.textContent = hi; els.signalEn.textContent = en;
    els.signal.querySelector("use").setAttribute("href", `#i-${glyph}`);

    let mode, label;
    if (!ws || ["offline", "dropped", "busy", "unavailable", "ended"].includes(state)) {
      mode = "start"; label = ["कॉल शुरू करें", "Start call", "phone"];
    } else if (state.startsWith("handoff_")) {
      mode = "busy";
      label = handoffState === "live" ? ["एजेंट से बात", "Talking to the support team", "person"]
        : ["रुकिए", "Waiting for the support team", "dots"];
    } else if (state === "preparing") {
      mode = "busy"; label = ["रुकिए", "Getting the mic ready", "dots"];
    } else if (hands.on && ["listening", "hearing", "muted", "speaking", "transcribing", "thinking"].includes(state)) {
      // hands-free: the button is a mic switch; turns end by themselves when the caller pauses
      mode = hands.muted ? "muted" : state === "hearing" ? "recording" : "talk";
      label = hands.muted ? ["माइक चालू करें", "Mic off. Tap to turn on", "mic"]
        : ["माइक बंद करें", state === "hearing" ? "Listening. Tap to mute" : "Mic on. Tap to mute", "mic"];
    } else if (state === "recording") {
      mode = "recording"; label = ["भेजिए", "Tap to send", "send"];
    } else if (state === "speaking" || state === "idle") {
      mode = "talk"; label = ["बोलिए", state === "speaking" ? "Tap to interrupt and talk" : "Tap to talk", "mic"];
    } else {
      mode = "busy"; label = ["रुकिए", state === "connecting" ? "Connecting" : "Working on it", "dots"];
    }
    els.talk.dataset.mode = mode;
    els.talk.setAttribute("aria-disabled", mode === "busy" ? "true" : "false");
    els.talkHi.textContent = label[0]; els.talkEn.textContent = label[1];
    els.talk.querySelector("use").setAttribute("href", `#i-${label[2]}`);
    // "Send now" only while the hands-free mic is listening (and not while a turn is already on its way)
    els.sendNow.hidden = !(hands.on && hands.listening && ["listening", "hearing", "speaking"].includes(state));
    els.sendNow.dataset.hearing = String(state === "hearing");
    els.hangup.hidden = !ws || !ready || ["ended", "summarising", "dropped", "busy", "unavailable"].includes(state);
    if (handoffState === "ringing" && !playing && !ringer.on) ringer.start();
    if (handoffState !== "ringing" && ringer.on) ringer.stop();
    els.handoff.hidden = !handoffState || !ws || ["ended", "summarising", "dropped"].includes(state);
    const onLine = handoffState === "ringing" || handoffState === "live";
    els.handoff.dataset.mode = onLine ? "live" : "offer";
    els.handoff.setAttribute("aria-disabled", handoffState === "requesting" ? "true" : "false");
    els.handoffHi.textContent = handoffState === "ringing" ? "इंतज़ार बंद करें" : onLine ? "एजेंट कॉल खत्म करें" : "एजेंट से बात करें";
    els.handoffEn.textContent = handoffState === "ringing" ? "Stop waiting" : onLine ? "End the call with the team" : "Talk to a person";
    els.callbackInstead.hidden = handoffState !== "ringing";
    els.callback.hidden = !callbackOpen || !ws || ["ended", "summarising", "dropped"].includes(state);
    els.repeat.hidden = !ws || !ready || !hasReply || inHandoff || !["idle", "speaking", "listening", "muted"].includes(state);
    els.elderly.setAttribute("aria-pressed", String(elderly));
    document.body.classList.toggle("is-elderly", elderly);
    // The call's language (agent/languages.py) is fixed when the call starts: pick it before, not during.
    // A custom demo agent has its own language, chosen on its card.
    els.langRow.hidden = !!custom || !languagesOn;
    els.language.disabled = mode !== "start";
  }

  function setElderly(on, tell) {
    elderly = on;
    if (tell) send({ type: "elderly", on });
    render();
  }

  function scrollTurns() { els.turns.scrollTop = els.turns.scrollHeight; }

  function addTurn(kind, text) {
    els.empty.hidden = true;
    els.turns.querySelectorAll(".turn:not(.turn--old)").forEach((t) => t.classList.add("turn--old"));
    const li = document.createElement("li");
    li.className = `turn turn--${kind}`;
    const who = kind === "caller" ? ['<span lang="hi">आप</span>', "You"]
      : kind === "error" ? ['<span lang="hi">सूचना</span>', "Notice"]
      : kind === "info" ? ['<span lang="hi">सूचना</span>', "Support"]
      : kind === "booking" ? ['<span lang="hi">बुकिंग मिली</span>', "Booking found"]
      : custom ? ['<span lang="hi">एजेंट</span>', ""] : ['<span lang="hi">एयरजीनी</span>', "AirGenie"];
    li.innerHTML = `<p class="turn__who">${who[0]}<span></span></p><div class="turn__body"><p class="turn__text"></p></div>`;
    li.querySelector(".turn__who span:last-child").textContent = who[1] || (custom && custom.name) || "Agent";
    li.querySelector(".turn__text").textContent = text || "";
    els.turns.appendChild(li);
    scrollTurns();
    return li;
  }

  function agentRow() {
    if (!currentAgent) {
      currentAgent = addTurn("agent", "");
      currentAgent.querySelector(".turn__text").innerHTML = `<span class="turn__pending">${icon("dots")}</span>`;
      currentAgent.dataset.empty = "1";
    }
    return currentAgent;
  }

  function appendAgentText(text) {
    const row = agentRow();
    const p = row.querySelector(".turn__text");
    if (row.dataset.empty) { p.textContent = ""; delete row.dataset.empty; }
    p.textContent += text;
    scrollTurns();
  }

  function notice(text) { addTurn("error", text); }

  // PNR capture: the booking AirGenie found, as a card in the conversation.
  const STATUS = { delayed: "Delayed", cancelled: "Cancelled", on_time: "On time", scheduled: "On time",
                   denied_boarding: "Denied boarding", completed: "Flown", departed: "Departed" };
  function showBooking(b) {
    const when = (iso) => {
      try { return new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }); }
      catch (_) { return iso || ""; }
    };
    const status = (f) => {
      const s = STATUS[f.status] || String(f.status || "").replace(/_/g, " ");
      if (f.status !== "delayed" || !f.delay_minutes) return s;
      const h = Math.floor(f.delay_minutes / 60), mins = f.delay_minutes % 60;
      return `${s} ${h ? `${h} h ` : ""}${mins ? `${mins} min` : ""}`.trim();
    };
    const lines = [`PNR ${b.pnr} · ${(b.passengers || []).join(", ")}`]
      .concat((b.flights || []).map((f) => `${f.flight_no} ${f.from_city} → ${f.to_city} · ${when(f.scheduled_departure)} · ${status(f)}`));
    const row = addTurn("booking", lines.join("\n"));
    row.querySelector(".turn__text").style.whiteSpace = "pre-line";
  }
  function info(text) { addTurn("info", text); }

  const secs = (ms) => (ms == null ? null : (ms / 1000).toFixed(1));
  const TOOL_NAMES = {
    get_booking: "booking lookup", get_baggage_allowance: "baggage allowance", get_baggage_charges: "baggage charges",
    get_change_cancellation_rules: "change rules", get_refund_timeline: "refund timeline",
    get_delay_entitlements: "delay entitlements", get_denied_boarding_compensation: "denied-boarding compensation",
    get_cancellation_compensation: "cancellation compensation", get_downgrade_reimbursement: "downgrade refund",
    request_special_assistance: "assistance request", update_contact_details: "contact details update",
    request_refund: "refund request",
  };

  // The server can finish a turn before its first clip has started playing; wait for it (up to 5 s).
  function pinWhenHeard(row, timings, tools, tries = 0) {
    if (!firstAudioAt && tries < 50 && player.active()) { setTimeout(() => pinWhenHeard(row, timings, tools, tries + 1), 100); return; }
    pinTimings(row, timings, tools);
  }

  function pinTimings(row, timings, tools) {
    if (!row || !timings) return;
    const pins = document.createElement("div");
    pins.className = "pins";
    const add = (cls, label, value) => {
      if (value == null) return;
      const s = document.createElement("span");
      s.className = `pin ${cls}`;
      s.innerHTML = `${label} <b></b>`;
      s.querySelector("b").textContent = value;
      pins.appendChild(s);
    };
    const heard = firstAudioAt ? firstAudioAt - turnSentAt : null;
    const began = firstDeltaAt ? firstDeltaAt - turnSentAt : null;
    add("pin--key", "Voice back in", heard != null ? `${secs(heard)} s` : null);
    add("", "Speech to text", timings.stt_ms != null ? `${secs(timings.stt_ms)} s` : null);
    add("", "Answer began", began != null ? `${secs(began)} s` : null);
    if (tools && tools.length) add("pin--tools", "Checked", tools.map((t) => TOOL_NAMES[t] || t).join(", "));
    row.appendChild(pins);
    scrollTurns();
    if (heard != null) {
      heardTimes.push(heard);
      const sorted = [...heardTimes].sort((a, b) => a - b);
      const median = sorted[Math.floor((sorted.length - 1) / 2)];
      els.liveStats.hidden = false;
      els.liveStats.textContent = `In your call so far: AirGenie's voice came back a median of ${secs(median)} s after you finished, across ${heardTimes.length} ${heardTimes.length === 1 ? "turn" : "turns"}.`;
    }
  }

  /* ---------------- playback: a gapless queue of WAV clips ---------------- */
  const player = (() => {
    let ctx = null, bus = null, nextTime = 0, live = 0, chain = Promise.resolve(), gen = 0;
    const sources = new Set();
    // Phones drop playback volume a lot while the mic is open: echo cancellation puts iOS and Android into
    // voice-call audio mode (2026-12-13, "volume reduces significantly when using the microphone on the phone").
    // Everything the caller hears goes through one bus: +6 dB on touch devices, then a limiter so it can't clip.
    const PHONE_GAIN = window.matchMedia && matchMedia("(pointer: coarse)").matches ? 2.0 : 1.0;
    return {
      context() { return ctx || (ctx = new (window.AudioContext || window.webkitAudioContext)()); },
      output() {
        if (bus) return bus;
        const c = this.context(), limiter = c.createDynamicsCompressor();
        limiter.threshold.value = -3; limiter.knee.value = 0; limiter.ratio.value = 20;
        limiter.attack.value = 0.002; limiter.release.value = 0.1;
        bus = c.createGain(); bus.gain.value = PHONE_GAIN;
        bus.connect(limiter); limiter.connect(c.destination);
        return bus;
      },
      resume() { const c = this.context(); if (c.state === "suspended") c.resume(); },
      active() { return live > 0; },
      enqueue(buffer, onStart) {
        const myGen = gen, c = this.context();
        live++;
        // stop() zeroes `live` and bumps `gen`; clips from before a stop must not count down again, or `live` goes
        // negative and later replies look silent (which would also loosen the barge-in threshold).
        chain = chain.then(() => c.decodeAudioData(buffer)).then((audio) => {
          if (myGen !== gen) return;
          const src = c.createBufferSource();
          src.buffer = audio; src.connect(this.output());
          const at = Math.max(c.currentTime + 0.03, nextTime);
          src.start(at); nextTime = at + audio.duration; sources.add(src);
          if (onStart) setTimeout(onStart, Math.max(0, (at - c.currentTime) * 1000));
          src.onended = () => { sources.delete(src); if (myGen === gen) live--; render(); };
        }).catch(() => { if (myGen === gen) live--; render(); });
        render();
      },
      stop() { gen++; sources.forEach((s) => { try { s.stop(); } catch (_) {} }); sources.clear(); live = 0; nextTime = 0; render(); },
    };
  })();

  /* ---------------- microphone: capture at device rate, send 16 kHz int16 ---------------- */
  const mic = (() => {
    let stream = null, node = null, chunks = [], recording = false, rate = 48000;
    const WORKLET = `class R extends AudioWorkletProcessor{process(i){const c=i[0]&&i[0][0];if(c)this.port.postMessage(c.slice(0));return true}}registerProcessor("rec",R);`;
    async function ensure() {
      if (node) return;
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("insecure");
      const ctx = player.context();
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      const src = ctx.createMediaStreamSource(stream);
      rate = ctx.sampleRate;
      const sink = ctx.createGain(); sink.gain.value = 0; sink.connect(ctx.destination);
      if (ctx.audioWorklet) {
        await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" })));
        node = new AudioWorkletNode(ctx, "rec");
        node.port.onmessage = (e) => { if (recording) chunks.push(e.data); };
      } else {
        node = ctx.createScriptProcessor(4096, 1, 1);
        node.onaudioprocess = (e) => { if (recording) chunks.push(new Float32Array(e.inputBuffer.getChannelData(0))); };
      }
      src.connect(node); node.connect(sink);
    }
    function toInt16At16k() {
      const total = chunks.reduce((n, c) => n + c.length, 0);
      const all = new Float32Array(total); let o = 0;
      for (const c of chunks) { all.set(c, o); o += c.length; }
      const ratio = rate / 16000, outLen = Math.floor(total / ratio), out = new Int16Array(outLen);
      for (let i = 0; i < outLen; i++) {      // box-filter average over each output sample's window
        const a = Math.floor(i * ratio), b = Math.min(total, Math.floor((i + 1) * ratio));
        let s = 0; for (let j = a; j < b; j++) s += all[j];
        const v = Math.max(-1, Math.min(1, s / Math.max(1, b - a)));
        out[i] = v < 0 ? v * 32768 : v * 32767;
      }
      return out;
    }
    return {
      async start() { await ensure(); chunks = []; recording = true; },
      stop() { recording = false; const pcm = toInt16At16k(); chunks = []; return pcm; },
      get recording() { return recording; },
    };
  })();

  function toInt16(f32) {
    const out = new Int16Array(f32.length);
    for (let i = 0; i < f32.length; i++) { const v = Math.max(-1, Math.min(1, f32[i])); out[i] = v < 0 ? v * 32768 : v * 32767; }
    return out;
  }

  /* ---------------- hands-free: Silero VAD in the page cuts each turn ---------------- */
  // The mic stays open for the whole call; a turn is sent when the caller pauses. While AirGenie's own voice is
  // playing, speech must be confident and last half a second before it counts (barge-in), so the voice leaking
  // from laptop speakers past echo cancellation doesn't interrupt itself. Elderly mode waits longer in pauses.
  const VAD_BASE = "/vendor/vad/";
  // The VAD's model and runtime are ~17 MB. On the public site they come from jsDelivr (byte-identical copies of the
  // vendored files): through the tunnel they were served from the Mac's own upload, ~10 s on venue Wi-Fi and not
  // cached by Cloudflare, and the mic isn't listening until they arrive. On localhost / a LAN address they come from
  // the Mac (works with no internet). If the CDN fails, the vendored copy is tried.
  const VAD_CDN = { assets: "https://cdn.jsdelivr.net/npm/@ricky0123/vad-web@0.0.31/dist/",
                    wasm: "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.31.1/dist/" };
  const VAD_FROM_CDN = !/^(localhost$|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[?::1)/.test(location.hostname);
  const vadBases = (cdn) => cdn ? { baseAssetPath: VAD_CDN.assets, onnxWASMBasePath: VAD_CDN.wasm }
                                : { baseAssetPath: VAD_BASE, onnxWASMBasePath: VAD_BASE };
  // negativeSpeechThreshold 0.3: a soft word ending still counts as speech rather than starting the pause.
  const LISTEN = { positiveSpeechThreshold: 0.5, negativeSpeechThreshold: 0.3, minSpeechMs: 300 };
  const OVER_PLAYBACK = { positiveSpeechThreshold: 0.85, negativeSpeechThreshold: 0.65, minSpeechMs: 500 };
  // How long a silence ends the caller's turn. 800 ms cut callers off mid-sentence (2026-12-12: a pause to think or
  // to recall a PNR was taken as the end), so 1.3 s; elderly callers pause longer still.
  const PAUSE_MS = 1300, ELDERLY_PAUSE_MS = 2000;
  // "Send now": in a noisy room the VAD may never hear the pause that ends a turn, so the caller can send by hand.
  // The page keeps its own copy of the last SEND_KEEP_S of mic frames (16 kHz, 32 ms each, from onFrameProcessed)
  // and sends from where speech started (or the last few seconds), then resets the VAD's own unfinished turn.
  // MAX_TURN_S: in a noisy room the VAD can hear "speech" without end (chatter is speech to it) and never send, so a
  // turn is cut and sent automatically after this long. MAX_SEND_S: the most a turn sends, kept under the server's
  // 30 s cap, taken from the end, where the caller's words are when the turn started on room noise.
  const SEND_KEEP_S = 30, SEND_LOOKBACK_S = 10, FRAME_S = 512 / 16000, MAX_TURN_S = 20, MAX_SEND_S = 25;
  const hands = (() => {
    let vad = null, loading = null, failed = false, active = false, muted = false, applied = "";
    let chain = Promise.resolve();   // start/pause are async; run them in order
    let frames = [], base = 0, seq = 0;        // frames[i] is frame number base + i
    let speechSeq = -1, lastCut = 0, ignoreEndUntil = 0, wasPlaying = false, cutting = false;
    let lastManual = false;   // the turn in flight was sent by hand (or cut by time): say so if it had no words
    function onFrameProcessed(_probs, frame) {
      frames.push(frame); seq++;
      while (frames.length * FRAME_S > SEND_KEEP_S) { frames.shift(); base++; }
      // Never-ending "speech" (room noise): send the turn anyway rather than wait forever.
      if (speechSeq >= 0 && !cutting && !player.active() && (seq - speechSeq) * FRAME_S > MAX_TURN_S) {
        cutting = true;
        console.info(`AirGenie: speech went on for ${MAX_TURN_S} s without a pause (noisy room?); sending the turn now`);
        setTimeout(() => { cutting = false; send_(true); }, 0);
      }
    }
    function onSpeechStart() { speechSeq = Math.max(0, seq - 10); }   // ~0.3 s before, like preSpeechPadMs
    const settings = () => ({ ...(player.active() ? OVER_PLAYBACK : LISTEN), redemptionMs: elderly ? ELDERLY_PAUSE_MS : PAUSE_MS });
    const callOpen = () => !!ws && ready && !["ended", "summarising", "dropped", "busy", "unavailable", "offline"].includes(serverState);
    const wanted = () => !!vad && !muted && callOpen() && !["requesting", "ringing", "live"].includes(handoffState);

    function onSpeechRealStart() {
      if (player.active()) { player.stop(); dropAudio = true; }   // barge-in: the caller talks over AirGenie
      localState = "hearing"; render();
    }
    function onSpeechEnd(audio) {
      speechSeq = -1; lastCut = seq;
      if (performance.now() < ignoreEndUntil) return;   // already sent with "Send now"
      if (localState === "hearing") localState = null;
      if (!wanted()) { render(); return; }
      lastManual = false;
      console.info(`AirGenie: sent ${(audio.length / 16000).toFixed(1)} s of audio (pause heard)`);
      beginTurn();
      serverState = "transcribing";
      send(toInt16(audio).buffer);
      render();
    }
    function onVADMisfire() { speechSeq = -1; if (localState === "hearing") { localState = null; render(); } }

    function send_(auto) {
        if (!vad || !wanted()) return false;
        const from = Math.max(base, lastCut, seq - Math.round(MAX_SEND_S / FRAME_S),
                              speechSeq >= 0 ? speechSeq : seq - Math.round(SEND_LOOKBACK_S / FRAME_S));
        const parts = frames.slice(from - base);
        const n = parts.reduce((a, f) => a + f.length, 0);
        if (n < 16000 * 0.3) return false;
        const audio = new Float32Array(n);
        let at = 0; parts.forEach((f) => { audio.set(f, at); at += f.length; });
        speechSeq = -1; lastCut = seq; ignoreEndUntil = performance.now() + 500;
        if (player.active()) { player.stop(); dropAudio = true; }
        // Drop the VAD's unfinished turn (submitUserSpeechOnPause is off) so it doesn't send the same words again.
        chain = chain.then(() => vad.pause()).then(() => (active ? vad.start() : null)).catch((err) => console.warn("VAD", err));
        localState = null;
        lastManual = true;
        console.info(`AirGenie: sent ${(n / 16000).toFixed(1)} s of audio (${auto ? "cut by time" : "Send now"})`);
        beginTurn();
        serverState = "transcribing";
        send(toInt16(audio).buffer);
        render();
        return true;
    }

    return {
      get on() { return !!vad; },
      get muted() { return muted; },
      get loading() { return !!loading; },
      get listening() { return wanted(); },
      /** Send what the caller has said so far, without waiting for the VAD to hear a pause. False if too short. */
      sendNow() { return send_(false); },
      get lastManual() { return lastManual; },
      /** Load the model (on the Start call tap, so the browser allows the mic). False: push-to-talk instead. */
      load() {
        if (vad || failed) return Promise.resolve(!!vad);
        if (loading) return loading;
        if (!window.vad || !window.ort) { failed = true; return Promise.resolve(false); }
        window.ort.env.wasm.numThreads = 1;   // no cross-origin isolation here, so no wasm threads
        const make = (cdn) => window.vad.MicVAD.new({
          model: "v5", ...vadBases(cdn), startOnLoad: false,
          audioContext: player.context(), submitUserSpeechOnPause: false, preSpeechPadMs: 300, ...settings(),
          onSpeechStart, onSpeechRealStart, onSpeechEnd, onVADMisfire, onFrameProcessed,
        });
        loading = make(VAD_FROM_CDN).catch((err) => {
          if (!VAD_FROM_CDN || (err && err.name === "NotAllowedError")) throw err;
          console.warn("VAD from the CDN failed; trying this server's copy", err);
          return make(false);
        }).then((v) => { vad = v; applied = ""; loading = null; render(); return true; }).catch((err) => {
          failed = true; loading = null;
          console.warn("Silero VAD failed to load; using push-to-talk", err);
          notice(err && err.name === "NotAllowedError"
            ? "The microphone is blocked. Allow microphone access for this site (the icon in the address bar), or type your question below."
            : "Hands-free listening couldn't start in this browser, so it's tap to talk: tap, ask, then tap again.");
          render();
          return false;
        });
        return loading;
      },
      /** Match the VAD to the call: listening or paused, and normal or barge-in thresholds. Called from render(). */
      sync() {
        if (!vad) return;
        const on = wanted();
        if (on !== active) {
          active = on;
          if (!on && localState === "hearing") localState = null;
          chain = chain.then(() => (on ? vad.start() : vad.pause())).catch((err) => console.warn("VAD", err));
        }
        const playing = player.active();
        if (wasPlaying && !playing) lastCut = seq;   // AirGenie's own voice is never part of a hand-sent turn
        wasPlaying = playing;
        const key = `${playing}|${elderly}`;
        if (key !== applied) { applied = key; vad.setOptions(settings()); }
      },
      toggleMute() { muted = !muted; render(); },
      reset() { muted = false; },
    };
  })();

  /* ---------------- socket ---------------- */
  function connect() {
    resetCall();
    localState = "connecting"; render();
    hands.load();
    if (ws) { ws.onclose = null; ws.onmessage = null; ws.close(); }
    const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;
    const sock = new WebSocket(url);
    ws = sock;
    sock.binaryType = "arraybuffer";
    sock.onopen = () => {
      if (pendingText) dropAudio = true;   // started from a sample question: skip the spoken greeting
      sock.send(JSON.stringify(custom
        ? { type: "start", elderly, agent: custom.id, voice: custom.voice, language: custom.language }
        : { type: "start", elderly, ...(els.language.value !== "auto" && { language: els.language.value }) }));
    };
    sock.onmessage = (e) => (typeof e.data === "string" ? onMessage(JSON.parse(e.data)) : onAudio(e.data));
    sock.onclose = () => {
      if (ws !== sock) return;
      const wasLive = !["ended", "busy", "unavailable"].includes(serverState);
      ws = null; ready = false; localState = null;
      if (mic.recording) mic.stop();
      if (wasLive) { serverState = "dropped"; notice("The line dropped. Press Start call to try again."); }
      render();
    };
  }

  function send(obj) { if (ws && ws.readyState === 1) ws.send(typeof obj === "string" || obj instanceof ArrayBuffer ? obj : JSON.stringify(obj)); }

  function beginTurn() {
    firstAudioAt = 0; firstDeltaAt = 0; turnSentAt = performance.now(); awaitingTranscript = true;
  }

  function onMessage(m) {
    switch (m.type) {
      case "ready":
        ready = true; localState = null;
        currentAgent = null;
        break;
      case "status":
        serverState = m.state;
        if (m.state !== "speaking" && localState === "connecting") localState = null;
        break;
      case "transcript":
        dropAudio = false; awaitingTranscript = false;
        if (m.text !== lastTyped) addTurn("caller", m.text);
        lastTyped = null;
        currentAgent = null;
        agentRow();
        break;
      case "delta":
        if (!firstDeltaAt && turnSentAt && !awaitingTranscript) firstDeltaAt = performance.now();
        appendAgentText(m.text);
        break;
      case "audio":
        pendingMeta = m;
        if (m.filler) {
          const row = agentRow();
          if (!row.querySelector(".turn__filler")) {
            const f = document.createElement("span"); f.className = "turn__filler"; f.textContent = `“${m.text}”`;
            row.querySelector(".turn__body").prepend(f);
          }
        }
        break;
      case "turn_done":
        hasReply = hasReply || !!m.timings || m.model === "repeat (no LLM call)";
        if (!m.timings) {                        // the greeting, or a repeat
          currentAgent = null;
          if (pendingText) { const t = pendingText; pendingText = null; sendText(t); }
        } else if (!awaitingTranscript) {
          pinWhenHeard(currentAgent, m.timings, m.tools);
        }
        break;
      case "nospeech":
        awaitingTranscript = false;
        if (hands.on && hands.lastManual) {   // sent by hand or cut by time, and still no words: tell the caller
          notice("I couldn't make out any words in that. Speak a little closer to the mic, then tap Send now.");
          break;
        }
        if (hands.on) break;                  // a cough or room noise in hands-free mode: just keep listening
        notice("I didn't hear any speech. Tap, say your question, then tap again. If it keeps happening, check that this site can use your microphone.");
        break;
      case "error":
        notice(m.message || "Something went wrong. Please try again.");
        break;
      case "busy":
        serverState = "busy"; notice(m.message);
        break;
      case "unavailable":                     // no API key, or models still loading
        serverState = "unavailable"; pendingText = null; notice(m.message);
        break;
      case "summary":
        showSummary(m.summary, m.notify, m.custom);
        break;
      case "booking":
        showBooking(m);
        break;
      case "handoff_offer":
        handoffState = "offered";
        if (m.reason === "upset") { info("Sorry this has been hard. A person from the support team can take over: tap “Talk to a person” and we'll ring the right team."); break; }
        info("You can talk to a person now: tap “Talk to a person” and we'll ring the right team. AirGenie stays here when you're done.");
        break;
      case "handoff_ringing":
        handoffState = "ringing"; callbackOpen = false;
        info(`AirGenie sent your call to the ${m.department_label} team with notes from this call, and is ringing them now. Please hold (up to ${m.wait_s} s), or ask for a callback instead.`);
        break;
      case "handoff_live":
        ringer.stop(); handoffState = "live"; player.stop(); goLive(m.agent, m.department_label);
        break;
      case "elderly":
        elderly = !!m.on;
        if (m.auto) info("Elderly mode is on: AirGenie will speak more slowly and simply. Say “repeat that” any time.");
        break;
      case "callback_offer":
        callbackOpen = true;
        els.callbackTeam.textContent = `Book a callback from ${m.department_label}`;
        if (m.phone && !els.callbackPhone.value) els.callbackPhone.value = m.phone;
        break;
      case "callback_invalid":
        notice(m.message); els.callbackPhone.focus();
        break;
      case "callback_booked":
        callbackOpen = false;
        info(`Callback booked: the ${m.department_label} team will call ${m.phone} ${m.when}. They already have the notes from this call.`);
        break;
      case "handoff_result":
        stopLive();
        handoffState = "offered";
        if (m.status === "completed") {
          info(`Your call with the support team has ended (${m.duration_s < 60 ? `${m.duration_s} s` : `${Math.round(m.duration_s / 60)} min`}). You're back with AirGenie.`);
        } else if (m.status === "caller ended" || m.status === "caller hung up") {
          info("You stopped waiting for the support team. You're back with AirGenie.");
        } else if (m.status === "caller chose a callback") {
          // the callback confirmation follows
        } else {
          notice("Nobody from the team is free just now, so you don't have to hold: book a callback below, or keep asking AirGenie.");
        }
        break;
    }
    render();
  }

  function onAudio(buffer) {
    if (handoffState === "live" && live) { live.play(buffer); return; }   // the support team's voice (raw PCM)
    if (dropAudio) { pendingMeta = null; return; }
    pendingMeta = null;
    player.enqueue(buffer, () => { if (!firstAudioAt && turnSentAt) firstAudioAt = performance.now(); });
  }

  /* ---------------- actions ---------------- */
  let lastTyped = null;

  function sendText(text) {
    text = (text || "").trim();
    if (!text) return;
    if (!ws) { pendingText = text; player.resume(); connect(); return; }
    if (!ready) { pendingText = text; return; }
    if (["thinking", "transcribing", "summarising"].includes(serverState)) {
      notice("One question at a time. Wait for AirGenie to start answering, then ask the next one.");
      return;
    }
    player.stop(); dropAudio = true;
    addTurn("caller", text); lastTyped = text;
    beginTurn();
    send({ type: "text", text });
  }

  async function onTalk() {
    player.resume();
    const mode = els.talk.dataset.mode;
    if (mode === "start") { connect(); return; }
    if (mode === "busy") return;
    if (hands.on) { hands.toggleMute(); return; }
    if (mode === "recording") { finishRecording(); return; }
    player.stop(); dropAudio = true;           // interrupt whatever is playing
    try {
      await mic.start();
      localState = "recording"; render();
    } catch (err) {
      notice(err && err.message === "insecure"
        ? "This page can't use the microphone over an insecure link. Open the https:// address, or type your question."
        : "The microphone is blocked. Allow microphone access for this site (the icon in the address bar), or type your question below.");
    }
  }

  function finishRecording() {
    if (!mic.recording) return;
    const pcm = mic.stop();
    localState = null;
    if (pcm.length < 16000 * 0.3) { notice("That was too short. Tap, say your question, then tap again."); render(); return; }
    beginTurn();
    serverState = "transcribing";
    send(pcm.buffer);
    render();
  }

  function showReport(summary) {
    const items = (summary && summary.items) || [];
    els.report.replaceChildren();
    items.forEach((it) => {
      const row = document.createElement("div");
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = it.field; dd.textContent = it.value;
      row.append(dt, dd); els.report.appendChild(row);
    });
    if (summary && summary.next_step) {
      const row = document.createElement("div"), dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = "Next step"; dd.textContent = summary.next_step; row.append(dt, dd); els.report.appendChild(row);
    }
    els.report.hidden = !els.report.children.length;
  }

  function showSummary(summary, wa, isCustom) {
    els.summary.hidden = false;
    els.report.hidden = true; els.want.hidden = !isCustom;
    els.wantPanel.hidden = true; els.wantButton.setAttribute("aria-expanded", "false");
    if (isCustom) {
      els.waStatus.textContent = ""; els.waBody.hidden = true;
      els.summaryNarrative.textContent = summary ? summary.narrative_summary
        : "The call ended before anything was said, so there is no report.";
      if (summary) showReport(summary);
      els.summary.scrollIntoView({ behavior: "smooth", block: "nearest" });
      return;
    }
    if (!summary) {
      els.summaryNarrative.textContent = "The call ended before any question was asked, so there is nothing to summarise.";
      els.waStatus.textContent = ""; els.waBody.hidden = true;
    } else {
      els.summaryNarrative.textContent = summary.narrative_summary;
      els.waBody.hidden = !wa;
      if (wa) {
        const app = wa.channel === "whatsapp" ? "WhatsApp" : "Telegram";
        els.waBody.textContent = wa.body;
        els.waStatus.innerHTML = icon("chat") + "<span></span>";
        els.waStatus.querySelector("span").textContent = wa.sent
          ? `Sent to the demo team's ${app}:`
          : (wa.error || "").includes("not configured")
            ? `${app} isn't connected on this server right now. This is the message it would send:`
            : (wa.error || "").includes("send limit")
              ? `This demo has used up its ${app} messages. This is the message it would have sent:`
              : `Couldn't reach ${app} just now. This is the message it would have sent:`;
      }
    }
    els.summary.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  /* ---------------- talk to a person: browser <-> our server <-> the rep's browser ---------------- */
  // Ringback while the support team is being rung: the Indian pattern, 400 Hz (made as 375 + 425 Hz, i.e. 400 Hz
  // modulated at 25 Hz) on for 0.4 s, off 0.2 s, on 0.4 s, off 2 s. Starts once the hold message has played.
  const ringer = (() => {
    let timer = null, nodes = [];
    function burst(ctx, at, length) {
      const g = ctx.createGain();
      g.gain.setValueAtTime(0, at);
      g.gain.linearRampToValueAtTime(0.12, at + 0.02);
      g.gain.setValueAtTime(0.12, at + length - 0.02);
      g.gain.linearRampToValueAtTime(0, at + length);
      g.connect(ctx.destination);
      [375, 425].forEach((f) => {
        const o = ctx.createOscillator(); o.frequency.value = f; o.connect(g);
        o.start(at); o.stop(at + length); nodes.push(o);
        o.onended = () => { nodes = nodes.filter((n) => n !== o); };
      });
    }
    function cycle() {
      const ctx = player.context(), t = ctx.currentTime + 0.05;
      burst(ctx, t, 0.4); burst(ctx, t + 0.6, 0.4);
    }
    return {
      start() { if (timer) return; cycle(); timer = setInterval(cycle, 3000); },
      stop() {
        clearInterval(timer); timer = null;
        nodes.forEach((o) => { try { o.stop(); } catch (_) {} }); nodes = [];
      },
      get on() { return timer !== null; },
    };
  })();

  function stopLive() {
    ringer.stop();
    if (live) { live.close(); live = null; }
  }

  async function goLive(agentName, team) {
    try {
      live = window.LiveAudio.create({ context: player.context(), output: player.output(), onFrame: (b) => send(b) });
      await live.startMic();
      info(`You're through to ${agentName || "a person"} from the ${team || "support"} team. Speak normally; tap “End the call with the team” when you're done.`);
    } catch (err) {
      notice("Your microphone is blocked, so the support team can't hear you. Allow microphone access, or end the call with the team and type to AirGenie.");
    }
  }

  function onHandoff() {
    if (handoffState === "ringing" || handoffState === "live") { send({ type: "handoff_end" }); return; }
    if (handoffState !== "offered") return;
    player.stop(); dropAudio = false;   // the hold message and what follows must play
    if (mic.recording) { mic.stop(); localState = null; }
    handoffState = "requesting"; localState = null;
    send({ type: "handoff_request" });
    render();
  }

  function resetCall() {
    stopLive(); handoffState = null; hasReply = false; callbackOpen = false; hands.reset();
    player.stop();
    els.turns.querySelectorAll(".turn").forEach((t) => t.remove());
    els.empty.hidden = false; els.summary.hidden = true; els.report.hidden = true; els.want.hidden = true;
    serverState = "offline"; ready = false; currentAgent = null; dropAudio = false; lastTyped = null;
    awaitingTranscript = false;
  }

  els.talk.addEventListener("click", onTalk);
  els.elderly.addEventListener("click", () => setElderly(!elderly, true));
  els.repeat.addEventListener("click", () => {
    player.resume(); player.stop(); dropAudio = false; if (mic.recording) { mic.stop(); localState = null; }
    beginTurn(); awaitingTranscript = false; currentAgent = null;   // a button repeat gets no transcript
    send({ type: "repeat" });
  });
  els.callbackInstead.addEventListener("click", () => { callbackOpen = true; els.callbackTeam.textContent = "Book a callback"; render(); els.callbackPhone.focus(); });
  els.callbackNo.addEventListener("click", () => { callbackOpen = false; send({ type: "callback_decline" }); render(); });
  els.callback.addEventListener("submit", (e) => {
    e.preventDefault();
    send({ type: "callback_request", phone: els.callbackPhone.value, when: els.callbackWhen.value });
  });
  els.handoff.addEventListener("click", onHandoff);
  els.hangup.addEventListener("click", () => { stopLive(); handoffState = null; player.stop(); if (mic.recording) mic.stop(); localState = null; send({ type: "end" }); serverState = "summarising"; render(); });
  els.again.addEventListener("click", () => { player.resume(); connect(); });
  els.form.addEventListener("submit", (e) => { e.preventDefault(); const t = els.input.value; els.input.value = ""; player.resume(); sendText(t); });
  document.querySelectorAll("[data-q]").forEach((b) => b.addEventListener("click", () => {
    player.resume();
    if (custom) leaveCustom();   // AirGenie's sample questions go to AirGenie
    if (b.classList.contains("tt__ask")) document.getElementById("try").scrollIntoView({ behavior: "smooth", block: "start" });
    sendText(b.dataset.q);
  }));

  function onSendNow() {
    player.resume();
    if (!hands.sendNow()) notice("Nothing to send yet: say your question, then tap Send now.");
  }
  els.sendNow.addEventListener("click", onSendNow);

  // Push-to-talk: hold the space bar to talk (when not typing). Hands-free: the space bar is "Send now".
  let spaceHeld = false;
  const typing = (t) => t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable);
  document.addEventListener("keydown", (e) => {
    if (e.code === "Space" && !e.repeat && !typing(e.target) && hands.on && !els.sendNow.hidden
        && !(e.target && e.target.tagName === "BUTTON")) {
      e.preventDefault(); onSendNow(); return;
    }
    if (e.code !== "Space" || e.repeat || typing(e.target) || !ws || !ready || hands.on) return;
    if (!["talk"].includes(els.talk.dataset.mode)) return;
    e.preventDefault(); spaceHeld = true; onTalk();
  });
  document.addEventListener("keyup", (e) => {
    if (e.code !== "Space" || !spaceHeld) return;
    e.preventDefault(); spaceHeld = false; finishRecording();
  });
  window.addEventListener("beforeunload", () => { if (ws) ws.close(); });

  // Download the VAD model and runtime (~17 MB) in the background once the page is idle, so "Start call" finds them
  // in the browser cache (the server lets it keep /vendor/ files for a week). Skipped when the visitor asked their
  // browser to save data.
  function prefetchVad() {
    if (navigator.connection && navigator.connection.saveData) return;
    const base = vadBases(VAD_FROM_CDN);
    [base.baseAssetPath + "silero_vad_v5.onnx", base.baseAssetPath + "vad.worklet.bundle.min.js",
     base.onnxWASMBasePath + "ort-wasm-simd-threaded.wasm", base.onnxWASMBasePath + "ort-wasm-simd-threaded.mjs"]
      .forEach((u) => fetch(u, { priority: "low" }).then((r) => r.arrayBuffer()).catch(() => {}));
  }
  const whenIdle = window.requestIdleCallback || ((fn) => setTimeout(fn, 1500));
  if (document.readyState === "complete") whenIdle(prefetchVad, { timeout: 4000 });
  else window.addEventListener("load", () => whenIdle(prefetchVad, { timeout: 4000 }));

  /* ---------------- custom demo agents (builder.js) ---------------- */
  function hangUpQuietly() {
    if (ws) { const s = ws; ws = null; s.onclose = null; s.onmessage = null; s.close(); }
    resetCall();
  }

  function applyMode() {
    els.console.dataset.mode = custom ? "custom" : "airgenie";
    els.agentBanner.hidden = !custom;
    els.customTickets.hidden = !custom;
    if (custom) {
      els.agentName.textContent = `${custom.name} · ${custom.business}`;
      els.customTicketsList.replaceChildren(...(custom.tryLines || []).map((q) => {
        const li = document.createElement("li"), b = document.createElement("button");
        b.type = "button"; b.className = "ticket"; b.textContent = q;
        b.addEventListener("click", () => { player.resume(); sendText(q); });
        li.appendChild(b); return li;
      }));
    }
    els.input.placeholder = custom ? "Type a message to the agent" : "Meri flight late hai, mujhe kya milega?";
    const help = $("talk-help");
    help.dataset.text = help.dataset.text || help.textContent;
    help.textContent = custom ? help.dataset.text.replace("AirGenie", custom.name) : help.dataset.text;
  }

  function leaveCustom() {
    custom = null; hangUpQuietly(); applyMode(); render();
  }

  els.agentBack.addEventListener("click", leaveCustom);
  els.wantButton.addEventListener("click", () => {
    const open = els.wantPanel.hidden;
    els.wantPanel.hidden = !open; els.wantButton.setAttribute("aria-expanded", String(open));
  });

  window.AirGenieCall = {
    /** Call a custom demo agent in the call panel above, hanging up any call in progress. */
    startCustom(agent) {
      player.resume();
      hangUpQuietly();
      custom = agent;
      applyMode();
      els.console.scrollIntoView({ behavior: "smooth", block: "start" });
      connect();
    },
    leaveCustom,
  };

  applyMode();
  render();
})();
