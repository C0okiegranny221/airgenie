# Silero VAD in the browser

Hands-free turn detection for the caller page (`web/app.js`). Served from here rather than a CDN, so the demo
works with no third-party fetches. Only `bundle.min.js` and `ort.wasm.min.js` load with the page; the model and the
14.8 MB WebAssembly runtime are fetched when a call starts, then cached by the browser.

| File | From | Licence |
|---|---|---|
| `bundle.min.js`, `vad.worklet.bundle.min.js`, `silero_vad_v5.onnx` | `@ricky0123/vad-web` 0.0.31 (`dist/`) | ISC (Silero VAD model: MIT) |
| `ort.wasm.min.js`, `ort-wasm-simd-threaded.mjs`, `ort-wasm-simd-threaded.wasm` | `onnxruntime-web` 1.31.1 (`dist/`) | MIT |

To update: `npm install @ricky0123/vad-web onnxruntime-web` in a scratch folder and copy the same files from each
package's `dist/`.
