# Silero VAD in the browser

Hands-free turn detection for the caller page (`web/app.js`). Served from here rather than a CDN, so the demo
works with no third-party fetches. Only `bundle.min.js` and `ort.wasm.min.js` load with the page; the model and the
14.8 MB WebAssembly runtime are fetched when a call starts, then cached by the browser.

On the public site (any host that isn't localhost or a private LAN address) `web/app.js` loads the model, worklet and
runtime from jsDelivr instead (`VAD_CDN`, the same versions, byte-identical), falling back to these files if the CDN
fails. Through the Cloudflare tunnel these files came from the Mac's own upload (~10 s on venue Wi-Fi; Cloudflare
doesn't cache .wasm/.onnx by default), and the mic isn't listening until they arrive. Keep `VAD_CDN`'s versions in
step with this table when updating.

| File | From | Licence |
|---|---|---|
| `bundle.min.js`, `vad.worklet.bundle.min.js`, `silero_vad_v5.onnx` | `@ricky0123/vad-web` 0.0.31 (`dist/`) | ISC (Silero VAD model: MIT) |
| `ort.wasm.min.js`, `ort-wasm-simd-threaded.mjs`, `ort-wasm-simd-threaded.wasm` | `onnxruntime-web` 1.31.1 (`dist/`) | MIT |

To update: `npm install @ricky0123/vad-web onnxruntime-web` in a scratch folder and copy the same files from each
package's `dist/`.
