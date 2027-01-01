# Running without Docker

The goal: install ShadowRealms with no Docker, podman, root or system packages. Every service runs as a plain process under your user, with its own Python, and the host only gives the NVIDIA driver (for the GPU parts). Models stay outside and are downloaded once.

Since 0.34.0 this is a normal install next to Docker, and my own site runs this way (see [Running the live site](#running-the-live-site-since-0340)). `./site.sh` drives either one ([RUNNING.md](../RUNNING.md#docker-or-native)). All numbers below were measured on 2026-12-20 on one machine (RTX 4080 SUPER, Ryzen 9 5950X, 62 GB RAM, Arch-based Linux), with the Docker site and the native trial running side by side on different ports, the native one on a copy of the live database.

## Why not one AppImage with containers inside

- Rootless podman needs `newuidmap`/`newgidmap` with file capabilities and `/etc/subuid` entries. Those can't come from inside an AppImage (its mount drops capabilities, and subuid needs root), and GPU containers also need the NVIDIA container toolkit on the host.
- So a bundle with containers inside would still need host setup, plus ~23 GB of images.
- Plain processes need none of that. The GPU driver (`libcuda`) always comes from the host; the CUDA libraries come with the Python wheels.
- AppImages need FUSE 2, which newer distros leave out, so the plan is a plain folder (tarball plus a build script), with an AppImage as an option later.

## What replaces what

| Docker service | Native | Where it comes from |
|---|---|---|
| backend (python:3.12-slim + pip) | gunicorn in `runtime/venv-backend` | Python 3.12 from python-build-standalone via uv |
| postgres:16-alpine | PostgreSQL 16.16 | portable build (theseus-rs/postgresql-binaries), needs only libc |
| redis:7-alpine | Redis 7.4.12 | built from source, no systemd/TLS, needs only libc (5.4 MB) |
| chromadb/chroma | `chroma run` from the backend venv | same chromadb package the backend already uses |
| monitoring (Python 3.11 image) | `monitoring/monitor.py` from the backend venv | |
| nginx:alpine | Caddy 2.11 | one static binary, config in `native/Caddyfile` |
| speech (CUDA 12.8 Ubuntu image) | uvicorn in `runtime/venv-speech` + static ffmpeg | CPU torch, cuBLAS/cuDNN wheels, ffmpeg from BtbN builds |

Everything lives under one folder (`SR_HOME`): `runtime/` (Python, venvs, binaries), `data/` (database, ChromaDB, uploads), `logs/`, `run/` (settings and pid files) and `web/` (the built frontend). The system Python is never used: uv runs with `UV_PYTHON_PREFERENCE=only-managed`, its own install dir and cache, and the venvs are `--relocatable`.

## Results

### Disk

| | Docker images | Native runtime |
|---|---|---|
| Backend | 10.9 GB | 0.55 GB (Python 113 MB + venv 435 MB) |
| Speech | 10.1 GB | 2.6 GB (venv) + 280 MB (ffmpeg, ffprobe) |
| PostgreSQL, Redis, ChromaDB, monitor, web server | 2.2 GB | 113 MB + 5 MB + (in the backend venv) + 50 MB |
| **Total** | **~23.2 GB** | **~3.7 GB** |

The backend shrank the most because the Docker image installed packages the code never imports: `torch` with its CUDA libraries, `sentence-transformers`, `Flask-SocketIO`, `python-socketio`, `uvicorn`, `loguru`, `healthcheck` and the test tools. Embeddings come from the model server since 0.33, so torch isn't needed. A second pass dropped SQLAlchemy, Flask-SQLAlchemy, Flask-Migrate, alembic, openai and pdfplumber, which nothing in `backend/`, `books/`, `monitoring/` or `ml/laya/` imports either (the tests still pass: 1631). The native list is `native/requirements-backend.txt`.

With Whisper (`--whisper`; the 2.6 GB in the table), the speech venv drops 869 MB of libraries Whisper and Pocket TTS don't load: cuDNN's precompiled-engine and RNN libraries, the alternative NVRTC build and networkx. Tested by moving them aside and running Piper, Pocket TTS and Whisper (EN and EL) again; warm transcription stayed at 0.26 s. sympy stays: torch imports it for Pocket TTS (removing it broke Pocket TTS).

### Time

| | Docker | Native |
|---|---|---|
| Build the runtime from nothing (site, no voice) | not measured | **38 s** (`native/build.sh`) |
| Start the whole stack, stopped → site answering | ~9 s (with speech) | **1.9 s** (with speech; 4 runs, all 1.9-2.0 s) |
| Backend alone to healthy | | 1.0 s |
| Backend unit tests | 1608 passed (in the image) | 1631 passed, 1 skipped, 28 s |

### Speed

Same 1000 authenticated requests (`GET /api/campaigns/`, 10 at a time, through the web server; the rate limiter answered 400 of them with 429 in both runs, so the mix is the same):

| | Docker (nginx) | Native (Caddy) |
|---|---|---|
| Requests per second | 390 | **469** |
| Average | 25.6 ms | **21.3 ms** |
| 99th percentile | 61 ms | **44 ms** |

Gzip output is within 4% (the main JS bundle: 226 KB from nginx, 234 KB from Caddy).

Speech (same clip, same model, both on the GPU):

| | Docker | Native |
|---|---|---|
| Text to speech, first line (Piper) | 0.56 s | 0.47 s |
| Speech to text, first clip (includes loading Whisper) | 3.3 s | 2.7 s |
| Speech to text, next clip | 0.7 s | 0.7 s |

The transcription was word for word in both.

### Memory (resident + swap, after the same requests)

| | Docker | Native |
|---|---|---|
| Backend (gunicorn, 2 workers) | 267 MB | 310 MB |
| PostgreSQL | 21 MB | 16 MB |
| Redis | 6 MB | 7 MB |
| ChromaDB | 47 MB | 105 MB (Python wrapper around the same Rust core) |
| Monitor | 26 MB | 25 MB |
| Web server | 5 MB (nginx) | 28 MB (Caddy) |
| Speech, with Whisper loaded | 3.6 GB | 3.7 GB |
| Docker's own daemons (dockerd, containerd, shims, proxy) | 259 MB | none |

Overall memory is about the same. The native setup has no Docker daemons, which makes up for Caddy and ChromaDB using a bit more.

### Tried and not used

- **granian** (a Rust WSGI server) instead of gunicorn: 325 vs 319 requests per second straight to the backend, with a worse 99th percentile (49 vs 38 ms). The time goes into the app and the database, not the server, so it isn't worth the change.

## Code changes the native setup needed

- The monitor's `/status` port is off on native (`SR_MONITOR_PORT=0` in `sr-native.sh`): the backend reads the status file, and the port's default (8000) is also ChromaDB's. In Docker it listens inside the container and is published on `127.0.0.1:8001`. `SR_MONITOR_HOST` (default `127.0.0.1`) and `SR_MONITOR_PORT` change it.
- Logs: at `start`, a log in `logs/` over 20 MB whose service is not running is moved to `<name>.log.1` (one old copy kept). A site that is never restarted keeps growing its logs; use logrotate with `copytruncate` there.
- `SR_STATUS_FILE` sets where the monitor writes and the backend reads `system_status.json` (it was fixed at `/app/logs/`; the Docker default is unchanged).
- `setuptools` is in the native list because GPUtil still imports `distutils`, which Python 3.12 dropped.
- `SR_INVITES_FILE` sets where the invite codes are kept (default unchanged: `backend/invites.json`).

## Install

```bash
export SR_HOME=~/.local/share/shadowrealms   # the default; everything goes here
native/build.sh --voice                      # runtime (drop --voice for no speech; --whisper adds Whisper for an NVIDIA GPU)
native/setup.sh                              # new install: settings with fresh secrets, empty database
#   or, from a running Docker install (it holds the default ports, so pick others):
#   SR_HTTP_PORT=58080 SR_BACKEND_PORT=55000 SR_PG_PORT=55432 SR_REDIS_PORT=56379 \
#   SR_CHROMA_PORT=58000 SR_SPEECH_PORT=55055 native/setup.sh --from-docker ~/dev/shadowrealms-ai
#   (copies the settings, database, ChromaDB, voice clips and invite codes; Docker is only read)
native/sr-native.sh start                    # postgres, redis, chroma, monitor, backend, speech, web
native/sr-native.sh status | stop | restart | logs [name]
native/sr-native.sh update                   # after pulling new code (or ./site.sh update)
```

- `settings.env` in SR_HOME is the native `.env` (same keys). `native/render_env.py` turns it into the backend's and speech's environment at each start, with the native ports and paths; nothing comes from Docker.
- `update` runs `build.sh` again (with `--voice` if speech is installed, and `--whisper` if Whisper is), builds the frontend with `npm`, swaps it into `SR_HOME/web` and restarts. `/api/version` comes from the repo's `env.template`, so it follows the code.
- Everything runs in UTC, whatever the server's zone is: `render_env.py` sets `TZ` and `PGTZ`, and PostgreSQL gets `timezone = 'UTC'` (`start` adds the line to an older install). Stored times are UTC, as in Docker. The nightly backup still goes by the server's local hour ([BACKUPS.md](BACKUPS.md#nightly)).
- `stop` waits for every process to end (the backend gets up to 35 s to finish open requests, then it's killed), so a restart always finds the ports free.
- If `setup.sh` fails halfway it removes the database it had started to make; fix the problem and run it again.
- Ports default to 8080 (web), 5000, 5432, 6379, 8000, 5055; pass `SR_HTTP_PORT=...` etc. to `setup.sh`, or set them in `settings.env`.
- Each install keeps its own invite codes in `SR_HOME/invites.json` (`SR_INVITES_FILE`), so several installs can share one copy of the code.
- Models aren't copied: `SR_MODELS_DIR` (with `voice/` and `laya/model`); `--from-docker` points it at the Docker install's `data/`.

Tested on 2026-12-20: `--from-docker` from the live install (11 s, 50 tables, then login, campaigns, voice, an English and a Greek Storyteller reply), and a new empty install on other ports at the same time (50 tables, registration with an invite code, login).

## Running the live site (since 0.34.0)

The live site runs from the native install since 2026-12-20. `./site.sh` drives it (`SR_MODE=native` in `.env`, see [RUNNING.md](../RUNNING.md#docker-or-native)).

- Home: `~/.local/share/shadowrealms`, web on port 80 (Caddy with `cap_net_bind_service`), the other services on 55000 (backend), 55432 (PostgreSQL), 56379 (Redis), 58000 (ChromaDB), 55055 (speech), all on 127.0.0.1.
- `SR_TRUSTED_PROXY` in `settings.env` names the proxy in front. Caddy reads `X-Forwarded-For` right to left past it and sends the backend one entry, the player's address, the way nginx's realip did. A player sending their own header can't fake it.
- Switching back to Docker: `./site.sh stop`, `./site.sh mode docker`, `./site.sh start`. Docker's data is where it was at the switch; anything written on native since then needs a `pg_dump` from native (port 55432) restored into the Docker database first.

## Down alert

`scripts/sr-down-alert.sh` sends you a Telegram message when the site stops answering, and another when it's back. Put a bot token (from @BotFather) and your chat id in `settings.env`:

```
SR_ALERT_TELEGRAM_TOKEN=...
SR_ALERT_TELEGRAM_CHAT=...
```

then run `scripts/sr-down-alert.sh test` to check the message arrives, and `scripts/sr-down-alert.sh install` for a systemd user timer that checks every 5 minutes (`uninstall` removes it). It only alerts while the site is meant to be up: `./site.sh stop` never triggers it, a crash or a reboot does. A failed check is tried again 30 s later before it counts.

## No Ollama

The native install doesn't need Ollama. `render_env.py` writes `OLLAMA_URL=` (empty), and then:

- nothing falls back to llama3.2:3b any more: every AI role's chain is only the gate's models (Qwen4, Krikri);
- helper calls that name no role (dice, combat, the rest) go to the model of the table's language, the one already loaded, so there's no GPU swap;
- the admin panel doesn't offer Ollama, `/ai health` shows it as off, and an old admin pick of Ollama reads as the role's default.

Why: on 6 helper prompts (dice pools, a penalty, a summary, a JSON answer, two of them in Greek), llama3.2:3b got none of the 3 dice pools right, while Qwen4 and Krikri got all 3. gemma-4-E4B was tried too: on the GPU it pushes Qwen4 out (the next English message waited 20 s) and gave empty answers to 4 of 6, and on the CPU it ran at 12 tok/s with broken Greek.

| Model | Dice pools right | Speed | GPU |
|---|---|---|---|
| llama3.2:3b (Ollama) | 0 of 3 | 21 tok/s | no swap |
| gemma-4-E4B, GPU | 2 of 3, 4 empty answers | 135 tok/s | swaps Qwen4 out |
| gemma-4-E4B, CPU | 2 of 3, broken Greek | 12 tok/s | no swap |
| Qwen4 (loaded for English) | 3 of 3 | 150-200 tok/s | no swap |
| Krikri (loaded for Greek) | 3 of 3 | 115 tok/s | no swap |

`OLLAMA_URL` set but empty (or `off`) now means "no Ollama"; unset still means `localhost:11434`. `render_env.py` always writes it from `SR_OLLAMA_URL`, so an `OLLAMA_URL` line copied from a Docker `.env` doesn't count. A `UTILITY_PROVIDER` other than Ollama in `settings.env` is kept.

The cost: when the gate is down, a player gets "the AI is unavailable" instead of an answer from the small model. Set `SR_OLLAMA_URL` in `settings.env` to bring Ollama back. The Docker install leaves `OLLAMA_URL` as it was, so nothing changes there.

## Speech recognition on the CPU (tinyasr)

`build.sh --voice` also installs TinyASR and its models, so voice messages get transcribed even while the chat model fills the GPU. With `cargo` it's built here; without it, the program comes from the GitHub release of the same version. Whisper is an extra since 0.36 (`build.sh --whisper`); an install that already has it keeps it. Details and numbers in [VOICE.md](VOICE.md#transcription-tinyasr-and-whisper-as-an-extra).

## Not done yet

- llama-swap, llama.cpp and the gate bundled in the same folder (today they're already plain processes outside Docker).
- Trying it on a second machine and distro, and a tarball/AppImage build.
