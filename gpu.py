"""One lock around every local-model call (STT, TTS, embeddings, rerank). The web server runs several
calls at once; the models share the M2 GPU and are not safe to drive from several threads together.
LLM requests don't take the lock, so one caller's slow LLM turn never blocks another caller's speech."""
import threading

LOCK = threading.RLock()
