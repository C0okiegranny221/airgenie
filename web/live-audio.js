/* Live two-way audio over a WebSocket: the mic is streamed as 16 kHz 16-bit mono PCM frames (40 ms each) and
   incoming frames are played through a small jitter buffer. Used by the caller page (talking to the support team)
   and by the rep page. The server only relays the frames between the two sockets. */
window.LiveAudio = (() => {
  "use strict";
  const RATE = 16000, FRAME = 640;          // 40 ms at 16 kHz
  const LEAD_S = 0.08, MAX_AHEAD_S = 0.45;  // playback buffer: start 80 ms ahead, drop backlog beyond 450 ms
  const WORKLET = `class L extends AudioWorkletProcessor{process(i){const c=i[0]&&i[0][0];if(c)this.port.postMessage(c.slice(0));return true}}registerProcessor("live-cap",L);`;
  let workletUrl = null;

  function create({ context, onFrame, output }) {
    const ctx = context;
    let stream = null, src = null, node = null, sink = null, pending = [], pendingLen = 0, muted = false;
    let nextTime = 0;
    const out = ctx.createGain(); out.connect(output || ctx.destination);   // output: the page's bus (phone boost)
    const sources = new Set();

    function emit() {
      const ratio = ctx.sampleRate / RATE, need = Math.ceil(FRAME * ratio);
      while (pendingLen >= need) {
        const block = new Float32Array(need); let o = 0;
        while (o < need) {
          const head = pending[0], take = Math.min(head.length, need - o);
          block.set(head.subarray(0, take), o); o += take;
          if (take === head.length) pending.shift(); else pending[0] = head.subarray(take);
        }
        pendingLen -= need;
        const pcm = new Int16Array(FRAME);
        for (let i = 0; i < FRAME; i++) {          // box-filter average over each output sample's window
          const a = Math.floor(i * ratio), b = Math.min(need, Math.floor((i + 1) * ratio));
          let s = 0; for (let j = a; j < b; j++) s += block[j];
          const v = muted ? 0 : Math.max(-1, Math.min(1, s / Math.max(1, b - a)));
          pcm[i] = v < 0 ? v * 32768 : v * 32767;
        }
        onFrame(pcm.buffer);
      }
    }

    return {
      async startMic() {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("insecure");
        if (ctx.state === "suspended") await ctx.resume();
        stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
        src = ctx.createMediaStreamSource(stream);
        sink = ctx.createGain(); sink.gain.value = 0; sink.connect(ctx.destination);
        if (ctx.audioWorklet) {
          workletUrl = workletUrl || URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));
          await ctx.audioWorklet.addModule(workletUrl);
          node = new AudioWorkletNode(ctx, "live-cap");
          node.port.onmessage = (e) => { pending.push(e.data); pendingLen += e.data.length; emit(); };
        } else {
          node = ctx.createScriptProcessor(2048, 1, 1);
          node.onaudioprocess = (e) => { const d = new Float32Array(e.inputBuffer.getChannelData(0)); pending.push(d); pendingLen += d.length; emit(); };
        }
        src.connect(node); node.connect(sink);
      },
      stopMic() {
        try { src && src.disconnect(); node && node.disconnect(); sink && sink.disconnect(); } catch (_) {}
        if (stream) stream.getTracks().forEach((t) => t.stop());
        stream = src = node = sink = null; pending = []; pendingLen = 0;
      },
      setMuted(v) { muted = !!v; },
      play(buffer) {
        const pcm = new Int16Array(buffer);
        if (!pcm.length) return;
        const audio = ctx.createBuffer(1, pcm.length, RATE), ch = audio.getChannelData(0);
        for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
        const now = ctx.currentTime;
        if (nextTime < now + 0.01 || nextTime - now > MAX_AHEAD_S) nextTime = now + LEAD_S;  // underrun or backlog: resync
        const s = ctx.createBufferSource(); s.buffer = audio; s.connect(out);
        s.start(nextTime); nextTime += audio.duration;
        sources.add(s); s.onended = () => sources.delete(s);
      },
      stopPlayback() { sources.forEach((s) => { try { s.stop(); } catch (_) {} }); sources.clear(); nextTime = 0; },
      close() { this.stopMic(); this.stopPlayback(); try { out.disconnect(); } catch (_) {} },
    };
  }
  return { create };
})();
