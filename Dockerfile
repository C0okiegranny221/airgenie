# AirGenie web demo in one container: `docker compose up`, then open http://localhost:8080
#
# The project runs unchanged inside the container. Linux, CPU only (Docker can't use the Apple GPU), so spoken
# questions are slow to transcribe; typed questions are not. Speech and search models (~5 GB) download on first
# start into the `models` volume (see docker-compose.yml).
FROM python:3.11-slim-bookworm

# espeak-ng: Kokoro TTS phonemes. libsndfile1: soundfile. libportaudio2: lets `sounddevice` import (only main.py
# uses audio devices; the web demo streams audio through the browser). curl: healthcheck.
RUN apt-get update \
 && apt-get install -y --no-install-recommends espeak-ng libsndfile1 libportaudio2 curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.8.14 /uv /bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1 \
    PYTHONUNBUFFERED=1

# Dependencies first, so code changes don't reinstall them: exactly the versions in uv.lock, except that PyTorch
# comes as the CPU-only build of the same version. The locked Linux PyTorch pulls several GB of NVIDIA CUDA
# libraries (and triton) that a CPU container never uses.
COPY pyproject.toml uv.lock ./
RUN uv venv .venv \
 && uv export --frozen --no-dev --no-hashes --no-emit-project -o /tmp/requirements.txt \
 && TORCH=$(grep -E '^torch==' /tmp/requirements.txt | cut -d= -f3 | cut -d' ' -f1) \
 && grep -vE '^(torch|triton|nvidia-)' /tmp/requirements.txt > /tmp/requirements-cpu.txt \
 && uv pip install --python .venv "torch==${TORCH}" --index-url https://download.pytorch.org/whl/cpu \
 && uv pip install --python .venv -r /tmp/requirements-cpu.txt \
 && rm /tmp/requirements*.txt

COPY . .

ENV HF_HOME=/models/huggingface \
    TORCH_HOME=/models/torch \
    REPORT=0
EXPOSE 8080

# The web server answers at once; the models load in the background (~1 min when cached, much longer on the first
# start), and /api/health reports "ready": true when calls can start.
HEALTHCHECK --interval=30s --timeout=5s --start-period=600s --retries=3 \
  CMD curl -fs http://localhost:8080/api/health || exit 1

# server.py's own entry point listens on 127.0.0.1 only; uvicorn is started directly so the container can be
# reached from outside, with the same WebSocket keep-alive settings.
CMD [".venv/bin/uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8080", \
     "--ws-ping-interval", "20", "--ws-ping-timeout", "30"]
