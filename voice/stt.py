"""Local speech-to-text.

- hinglish (default): Oriserve Whisper-Hindi2Hinglish-Apex via transformers on the M2 GPU (MPS).
  Hindi, Hinglish and Indian-accented English all come out in Roman script
  ("Meri flight tin ghante late hai"), which keeps English airline terms searchable.
- english: Whisper large-v3-turbo via mlx-whisper, English only.
- An extra language picked for the call (agent/languages.py) always uses Whisper large-v3-turbo with that language
  forced, whatever STT_ENGINE says: 3-6% word errors on real Spanish/French/Italian/Portuguese speech. An Indian one
  uses AI4Bharat IndicConformer 600M (ONNX, CPU, ~0.3 s per 5 s of speech; 15-21% word errors on real speech, where
  Whisper made 70-88%). It writes the language's own script and numbers as words.
"""
import threading
import time
from functools import lru_cache

import numpy as np

from config import CONFIG
from gpu import LOCK

MIN_SECONDS = 0.3


@lru_cache(maxsize=1)
def _hinglish_pipeline():
    import torch
    from transformers import pipeline

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    return pipeline("automatic-speech-recognition", model=CONFIG.stt_hinglish_model, device=device,
                    dtype=torch.float16 if device == "mps" else torch.float32)


def _transcribe_hinglish(audio: np.ndarray) -> str:
    # The model writes Hinglish under Whisper's English language token.
    out = _hinglish_pipeline()({"raw": audio, "sampling_rate": 16000},
                               generate_kwargs={"language": "en", "task": "transcribe"})
    return out["text"].strip()


def _transcribe_english(audio: np.ndarray) -> str:
    import mlx_whisper

    result = mlx_whisper.transcribe(
        audio, path_or_hf_repo=CONFIG.stt_model, language="en", initial_prompt=CONFIG.stt_vocab,
        condition_on_previous_text=False, temperature=0.0,
    )
    text = result.get("text", "").strip()
    # Whisper sometimes echoes the vocabulary prompt on near-silent input.
    # Only treat it as an echo when it repeats several prompt terms, so "Refund." alone still gets through.
    echo = text.count(",") >= 2 and text.rstrip(".") in CONFIG.stt_vocab
    return "" if echo else text


def _transcribe_forced(audio: np.ndarray, code: str) -> str:
    """Whisper-turbo with the language fixed (no English vocabulary prompt, which pulls it towards English)."""
    import mlx_whisper

    result = mlx_whisper.transcribe(audio, path_or_hf_repo=CONFIG.stt_model, language=code,
                                    condition_on_previous_text=False, temperature=0.0)
    return result.get("text", "").strip()


# IndicConformer runs remote code from its repository: pinned to the revision reviewed in language_eval (benign: it
# loads the ONNX parts with onnxruntime and decodes), so an update upstream can't change what runs here.
CONFORMER_MODEL = "ai4bharat/indic-conformer-600m-multilingual"
CONFORMER_REVISION = "2a77d305038dfc502fd9464e7d028b90381976cb"
_conformer_lock = threading.Lock()  # CPU model: its own lock, so it never waits behind the GPU models


@lru_cache(maxsize=1)
def _conformer():
    from transformers import AutoModel

    return AutoModel.from_pretrained(CONFORMER_MODEL, revision=CONFORMER_REVISION, trust_remote_code=True)


def _transcribe_conformer(audio: np.ndarray, code: str, decoder: str) -> str:
    import torch

    with _conformer_lock, torch.no_grad():
        out = _conformer()(torch.from_numpy(audio).float().unsqueeze(0), code, decoder)
    return (out[0] if isinstance(out, (list, tuple)) else out).strip()


# What the Hinglish model writes for noise or echo (its training data had empty transcripts stored as "nan"): treated
# as no speech, or hands-free mode would turn a cough into a turn (2026-12-11: a "nan" turn ran a booking tool).
JUNK = {"nan", "none", "null", "n/a", "na", "..."}


def clean(text: str) -> str:
    """'' for a transcript with no real words."""
    t = text.strip()
    if t.lower().strip(" .!?,") in JUNK or not any(ch.isalpha() for ch in t):
        return ""
    return t


def transcribe(audio: np.ndarray, sample_rate: int = 16000, language: str | None = None) -> str:
    """Transcribe float32 mono 16 kHz audio. Returns '' for silence or very short audio. language: the call's
    language; an extra one (agent/languages.py) is transcribed by Whisper-turbo in that language."""
    from agent import languages

    extra = languages.get(language)
    if sample_rate != 16000:
        raise ValueError("expected 16 kHz audio")
    audio = np.asarray(audio, dtype=np.float32).flatten()
    if len(audio) < MIN_SECONDS * sample_rate or float(np.abs(audio).max(initial=0)) < 1e-3:
        return ""
    if extra and extra.stt == "conformer":
        return clean(_transcribe_conformer(audio, extra.code, extra.decoder))
    with LOCK:
        if extra:
            return clean(_transcribe_forced(audio, extra.code))
        return clean(_transcribe_hinglish(audio) if CONFIG.stt_engine == "hinglish" else _transcribe_english(audio))


def warm_language(language: str) -> None:
    """Load an extra language's recogniser ahead of the caller's first words (models are loaded on first use)."""
    rng = np.random.default_rng(0)
    transcribe((rng.standard_normal(16000) * 0.01).astype(np.float32), language=language)


def warmup() -> float:
    t0 = time.perf_counter()
    rng = np.random.default_rng(0)
    transcribe((rng.standard_normal(16000) * 0.01).astype(np.float32))
    return time.perf_counter() - t0
