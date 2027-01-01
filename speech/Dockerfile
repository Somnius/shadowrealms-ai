# Speech service: Piper and Pocket TTS for the voices, TinyASR for transcription, all on the CPU.
# WITH_WHISPER=1 (docker-compose.whisper.yml) adds Whisper for an NVIDIA GPU.
FROM rust:1.98-slim-bookworm AS tinyasr
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates curl && rm -rf /var/lib/apt/lists/*
COPY tinyasr /src
RUN cargo build --release --locked --manifest-path /src/Cargo.toml && /src/fetch-models.sh /models

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/*

# CPU torch first so pocket-tts does not pull the multi-GB CUDA build.
RUN pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt requirements-whisper.txt /srv/
RUN pip install -r /srv/requirements.txt
ARG WITH_WHISPER=0
RUN [ "$WITH_WHISPER" != 1 ] || pip install -r /srv/requirements-whisper.txt

COPY --from=tinyasr /src/target/release/sr-tinyasr /usr/local/bin/
COPY --from=tinyasr /models /opt/tinyasr
COPY tinyasr/LICENSE-tinyasr /opt/tinyasr/
COPY app /srv/app
WORKDIR /srv
RUN useradd -u 1000 -m speech || true
USER 1000

# The other models are mounted read-only; never download at run time.
ENV VOICE_MODELS_DIR=/models VOICE_CACHE_DIR=/cache VOICE_TINYASR_DIR=/opt/tinyasr HF_HOME=/models/hf \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_NUM_THREADS=2 \
    LD_LIBRARY_PATH=/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib
CMD ["sh", "-c", "exec nice -n 10 uvicorn app.main:app --host ${SPEECH_HOST:-127.0.0.1} --port ${SPEECH_PORT:-5055} --workers 1 --no-access-log"]
