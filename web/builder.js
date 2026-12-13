/* "Build your own agent": describe a business (one LLM call on the server) or pick a hand-written example (no LLM
   call), see the agent's card, choose a voice, and call it in the call panel above (app.js, window.AirGenieCall).
   Profiles can contain model-written text, so everything is written with textContent. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const els = { form: $("build-form"), input: $("build-input"), send: $("build-send"), status: $("build-status"),
                samples: $("build-samples"), card: $("agent-card") };
  if (!els.form) return;

  let busy = false;
  let previewAudio = null;   // the card's "Hear it" clip (one at a time)
  function stopPreview() { if (previewAudio) { previewAudio.pause(); previewAudio = null; } }
  const samplesByText = new Map();   // example description -> sample, so sending one unchanged costs no LLM call

  function el(tag, text, cls) {
    const e = document.createElement(tag);
    if (text != null) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }
  function list(title, items) {
    const box = el("div", null, "agent__block");
    box.appendChild(el("h4", title, "agent__label"));
    const ul = el("ul", null, "agent__list");
    (items || []).forEach((t) => ul.appendChild(el("li", t)));
    box.appendChild(ul);
    return box;
  }
  function setStatus(text, kind) { els.status.textContent = text || ""; els.status.dataset.kind = kind || ""; }

  /* ---------- the agent card ---------- */
  function choice(name, options, initial) {
    const group = el("div", null, "seg"); group.setAttribute("role", "radiogroup");
    let value = initial;
    options.forEach(([v, label]) => {
      const b = el("button", label, "seg__opt"); b.type = "button"; b.setAttribute("role", "radio");
      b.setAttribute("aria-checked", String(v === value));
      b.addEventListener("click", () => {
        value = v;
        group.querySelectorAll(".seg__opt").forEach((o) => o.setAttribute("aria-checked", String(o === b)));
        group.dispatchEvent(new Event("change"));
      });
      group.appendChild(b);
    });
    group.value = () => value;
    const wrap = el("div", null, "agent__choice");
    wrap.append(el("span", name, "agent__label"), group);
    return { wrap, group };
  }

  /** The card's language menu (English, Hindi, Hinglish and the extra call languages the server offers). */
  function languageMenu(options) {
    const group = el("select", null, "agent__select");
    group.setAttribute("aria-label", "Language");
    options.forEach((o) => { const opt = new Option(o.label, o.id); opt.lang = o.code || "en"; group.appendChild(opt); });
    const wrap = el("label", null, "agent__choice");
    wrap.append(el("span", "Language", "agent__label"), group);
    return { wrap, group, value: () => group.value, option: () => options[group.selectedIndex] || options[0] };
  }

  function showCard(id, p) {
    stopPreview();
    const card = els.card;
    card.replaceChildren();
    const head = el("header", null, "agent__head");
    const tags = el("p", null, "agent__tags");
    tags.append(el("span", p.label || p.industry, "tag tag--warn"),
                el("span", p.call_direction === "outbound" ? "Calls the customer" : "Answers customer calls", "tag tag--ok"));
    const title = el("h3", p.business, "agent__business"); title.id = "agent-business";
    head.append(tags, title, el("p", p.summary, "agent__summary"));
    card.appendChild(head);

    const grid = el("div", null, "agent__grid");
    grid.append(list("It helps with", p.handles), list("It politely won't", p.wont_handle),
                list("On the call it works through", p.call_flow),
                list("After the call, your team gets", (p.report_fields || []).map((f) => `${f.name}: ${f.description}`)));
    card.appendChild(grid);

    const facts = el("details", null, "agent__facts");
    facts.appendChild(el("summary", "Sample data it uses (invented for the demo)"));
    const ul = el("ul", null, "agent__list");
    (p.sample_facts || []).forEach((t) => ul.appendChild(el("li", t)));
    facts.appendChild(ul);
    card.appendChild(facts);

    const controls = el("div", null, "agent__controls");
    const voice = choice("Voice", [["female", `Female (${p.names.female[0]})`], ["male", `Male (${p.names.male[0]})`]], "female");
    const lang = languageMenu(p.language_options || [{ id: "english", label: "English", code: "en" },
      { id: "hindi", label: "हिंदी (Hindi)", code: "hi" }, { id: "hinglish", label: "Hinglish", code: "hi" }]);
    const fixedVoice = el("p", "", "agent__fixed");   // shown instead of the choice for a one-voice language
    const currentVoice = () => lang.option().voice || voice.group.value();
    const greetBox = el("div", null, "agent__greeting");
    const greet = el("p", null, "agent__greeting-text");
    const hear = el("button", null, "agent__hear"); hear.type = "button";
    const hearLabel = el("span", "Hear it");
    hear.innerHTML = '<svg aria-hidden="true"><use href="#i-speaker"/></svg>';
    hear.appendChild(hearLabel);
    greetBox.append(greet, hear);
    const setHear = (state) => {   // idle | loading | playing
      hear.dataset.state = state;
      hearLabel.textContent = state === "loading" ? "Loading…" : state === "playing" ? "Stop" : "Hear it";
    };
    hear.addEventListener("click", () => {
      if (previewAudio) { stopPreview(); setHear("idle"); return; }
      if (!p.greetings[currentVoice()][lang.value()]) return;   // still being prepared
      const params = new URLSearchParams({ voice: currentVoice(), language: lang.value() });
      const audio = new Audio(`/api/agents/${encodeURIComponent(id)}/preview?${params}`);
      previewAudio = audio; setHear("loading");
      audio.addEventListener("playing", () => { if (previewAudio === audio) setHear("playing"); });
      audio.addEventListener("ended", () => { if (previewAudio === audio) { previewAudio = null; setHear("idle"); } });
      audio.addEventListener("error", () => {
        if (previewAudio !== audio) return;
        previewAudio = null; setHear("idle");
        setStatus("Couldn't play the voice sample just now. The voices may still be loading; try again shortly.", "error");
      });
      audio.play().catch(() => {});
    });
    let asking = null;   // the language whose greeting is being fetched
    const showGreeting = () => {
      stopPreview(); setHear("idle");
      const l = lang.value(), opt = lang.option(), v = currentVoice();
      greet.lang = opt.code || "en";
      // A language with one voice (French, the Indian MMS voices): no Female/Male choice, just that voice.
      voice.wrap.hidden = !!opt.voice; fixedVoice.hidden = !opt.voice;
      fixedVoice.replaceChildren(el("span", "Voice", "agent__label"),
        el("span", opt.voice ? `${opt.voice === "female" ? "Female" : "Male"} (${p.names[opt.voice][0]}), the only voice in this language` : ""));
      const text = p.greetings[v][l];
      start.disabled = hear.disabled = !text;
      if (text) { greet.textContent = `“${text}”`; return; }   // exactly as it will be spoken
      // A generated agent's first time in this language: the server writes its greeting (one small LLM call).
      greet.textContent = "Preparing the greeting in this language…";
      if (asking === l) return;
      asking = l;
      fetch(`/api/agents/${encodeURIComponent(id)}/greeting?language=${encodeURIComponent(l)}`)
        .then((r) => r.json().then((j) => ({ ok: r.ok, j })))
        .then(({ ok, j }) => {
          if (!ok) throw new Error(j.error || "failed");
          Object.entries(j.greetings).forEach(([vv, t]) => { p.greetings[vv][l] = t; });
        })
        .catch((e) => setStatus(e.message && e.message !== "failed" ? e.message : "Couldn't prepare that language just now. Try again.", "error"))
        .finally(() => { asking = null; if (lang.value() === l) showGreeting(); });
    };
    const start = el("button", null, "plate plate--go plate--small agent__start"); start.type = "button";
    voice.group.addEventListener("change", showGreeting);
    lang.group.addEventListener("change", showGreeting);
    start.innerHTML = '<svg aria-hidden="true"><use href="#i-phone"/></svg><span class="plate__label"><span lang="hi">डेमो कॉल शुरू करें</span><span>Start demo call</span></span>';
    start.addEventListener("click", () => {
      if (!window.AirGenieCall) return;
      stopPreview(); setHear("idle");
      const v = currentVoice();
      window.AirGenieCall.startCustom({ id, voice: v, language: lang.value(), name: p.names[v][0],
                                        business: p.business, tryLines: p.try_saying || [] });
    });
    controls.append(voice.wrap, fixedVoice, lang.wrap, start);
    card.append(greetBox, controls);
    showGreeting();
    card.hidden = false;
    card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  /* ---------- examples (hand-written on the server: no LLM call) ---------- */
  fetch("/api/agents/samples").then((r) => r.json()).then(({ samples }) => {
    els.samples.replaceChildren(...samples.map((s) => {
      samplesByText.set(s.description, s);
      const li = el("li"), b = el("button", null, "ticket"); b.type = "button";
      b.append(el("span", s.label, "ticket__lang"), el("span", s.profile.business));
      b.addEventListener("click", () => {
        els.input.value = s.description;
        setStatus("");
        showCard(s.id, s.profile);
      });
      li.appendChild(b); return li;
    }));
  }).catch(() => {});

  /* ---------- describe your own (one LLM call) ---------- */
  async function create(description) {
    if (busy) return;
    busy = true; els.send.disabled = true; els.form.setAttribute("aria-busy", "true");
    setStatus("Writing your agent. This takes about ten seconds…", "busy");
    try {
      const r = await fetch("/api/agents", { method: "POST", headers: { "Content-Type": "application/json" },
                                             body: JSON.stringify({ description }) });
      const out = await r.json().catch(() => ({}));
      if (!r.ok) setStatus(out.error || "Something went wrong. Please try again.", "error");
      else if (out.refused) { setStatus(out.message, "error"); els.card.hidden = true; }
      else { setStatus("Here's your agent. Pick a voice and start the demo call.", "ok"); showCard(out.id, out.profile); }
    } catch (_) {
      setStatus("Couldn't reach the server. Please try again.", "error");
    } finally {
      busy = false; els.send.disabled = false; els.form.removeAttribute("aria-busy");
    }
  }

  els.form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = els.input.value.trim();
    if (text.length < 15) { setStatus("Describe the business and what its agent should do, in a sentence or two.", "error"); return; }
    const sample = samplesByText.get(text);
    if (sample) { setStatus(""); showCard(sample.id, sample.profile); return; }
    create(text);
  });
  els.input.addEventListener("keydown", (e) => {   // Enter sends, Shift+Enter adds a line
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); els.form.requestSubmit(); }
  });
})();
