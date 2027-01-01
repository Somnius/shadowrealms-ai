<div align="center">

# ShadowRealms AI

![ShadowRealms AI](assets/logos/shadowrealms-banner.png)

### Self-hosted AI Storyteller for World of Darkness chronicles

[![Version](https://img.shields.io/badge/version-0.35.0-blue.svg)](docs/CHANGELOG.md)
[![CI](https://github.com/Somnius/shadowrealms-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/Somnius/shadowrealms-ai/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Somnius/shadowrealms-ai/actions/workflows/codeql.yml/badge.svg)](https://github.com/Somnius/shadowrealms-ai/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow.svg)](LICENSE)

</div>

<div align="center">

### ▶ Watch the trailer

[![Trailer preview: a V5 roll from the Storyteller's roll chip ends in a bestial failure, then /ai explain on the dice card](assets/trailer/trailer-preview.webp)](https://github.com/Somnius/shadowrealms-ai/releases/download/trailer-v0.14.0/trailer_en_1080p60.mp4)

**[English (2:30)](https://github.com/Somnius/shadowrealms-ai/releases/download/trailer-v0.14.0/trailer_en_1080p60.mp4)** · **[Ελληνικά (2:30)](https://github.com/Somnius/shadowrealms-ai/releases/download/trailer-v0.14.0/trailer_el_1080p60.mp4)** · [release page](https://github.com/Somnius/shadowrealms-ai/releases/tag/trailer-v0.14.0)

<sub>Recorded on a demo copy of the app: real AI Storyteller replies from a local model, real server dice rolls, original score. The first trailer (v0.10.0) is still <a href="https://github.com/Somnius/shadowrealms-ai/releases/tag/trailer-v0.10.0">here</a>.</sub>

</div>

![A V5 chronicle in play: dice cards, a Rouse check, the AI Storyteller's reply and the character panel](assets/screenshots/v0.9/play-v5.webp)

| Sign-in | Chronicle hall | Bestial failure |
|---|---|---|
| ![Sign-in page with the animated sigil](assets/screenshots/v0.9/login-desktop.webp) | ![Chronicle hall with a Classic and a V5 chronicle](assets/screenshots/v0.9/hall.webp) | ![A V5 bestial failure with the blood-drip effect](assets/screenshots/v0.9/dice-bestial-failure.webp) |

| V5 character sheet | Playing in Greek | Theme preview |
|---|---|---|
| ![Read-only V5 character sheet](assets/screenshots/v0.9/character-sheet-v5.webp) | ![The play view with the interface and the Storyteller in Greek](assets/screenshots/v0.9/play-greek.webp) | ![The theme preview page at /showcase](assets/screenshots/v0.9/showcase-hero.webp) |

**Voice (0.16 to 0.22):** hear the chat read aloud, record your lines, read along.

| Read along | Recording on a phone | Reviewing before transcription |
|---|---|---|
| ![A Storyteller reply highlighted while it is read, the current sentence in the speaking bar](assets/screenshots/v0.22/read-along-desktop.webp) | ![The recorder on a phone with the timer and the pulsing ring](assets/screenshots/v0.22/recorder-animated.webp) | ![Reviewing a recording: slider, speed, language flags, Transcribe](assets/screenshots/v0.22/recorder-review-phone.webp) |

| Read this / Read from here | Your voice settings | A chronicle's voice settings |
|---|---|---|
| ![A message's menu on a phone with Read this and Read from here](assets/screenshots/v0.22/message-menu-phone.webp) | ![Profile, Voice settings](assets/screenshots/v0.22/voice-settings-desktop.webp) | ![Chronicle settings, Voice: read-out defaults and narrator voices](assets/screenshots/v0.22/chronicle-voice-desktop.webp) |

More: [the voice screenshots with captions](assets/screenshots/v0.22/README.md), [read along, animated](assets/screenshots/v0.22/read-along-animated.webp), [all v0.9 screenshots with captions](assets/screenshots/v0.9/README.md) and [a V5 roll, animated](assets/screenshots/v0.9/dice-roll-v5-animated.webp).

---

## What it is

ShadowRealms AI is a web app for running World of Darkness chronicles with an AI Storyteller. You host it yourself, in Docker or as a native install with no Docker at all, and the language models run on your own machine (through llama-swap or LM Studio), so the stories stay with you. Every chronicle is either Classic (oWoD Revised) or V5, and the interface and the Storyteller work in English and Greek.

## Features

### Rules editions

- Each chronicle picks **Classic** (Vampire, Werewolf, Mage on the Revised rules) or **V5** (Vampire: The Masquerade 5th edition) when it's created, and keeps it.
- Classic dice follow Revised: difficulty 2 to 10, 1s cancel successes, a botch only when nothing succeeded, specialties re-roll 10s, Willpower as one uncancellable success.
- V5 dice: Hunger dice, pairs of 10s, messy criticals, bestial and total failures, Willpower rerolls, Rouse checks.
- The Storyteller's prompt and the rule-book search follow the chronicle's edition. The rules as the app implements them: [Classic](docs/rules/CLASSIC_REVISED.md) and [V5](docs/rules/V5.md).

### Play

- Discord-style chat: grouped messages, unread counts, jump to present, in-character and out-of-character rooms.
- Live updates over server-sent events (falls back to polling).
- Dice cards: rolls are made and posted by the server, so a dice card in the chat is always a real roll.
- When the Storyteller calls for a roll, the server works out the pool from your sheet (specialties, Hunger, impairment) and the chat shows a roll chip that fills in the dice dialog.
- Copy, reply (with a quote) and delete on messages: players delete their own, the Storyteller and admins delete any. Scroll up to load older history.
- Slash commands with autocomplete: `/roll`, `/me`, `/chat` for everyone, and `/ai` commands for admins (`/ai help` lists them).
- One "Speaking as" control: your character, yourself out of character, or the Storyteller voice for staff.

### Voice

It runs on your own server, unless Google's Gemini voices are turned on (by a site admin, or by a player with their own key), in the optional speech service (Piper and Pocket TTS for the voices; TinyASR on the CPU for transcription, and Whisper on the GPU as an extra). Details in [docs/VOICE.md](docs/VOICE.md).

- **Listen.** The ear in a room's header reads the chat aloud, with the phone's own voices or the server's. A character speaks with a voice of its gender (female, male or neutral, set on its sheet), or a voice its player picks; the Storyteller, actions and dice use the chronicle's narrator voice, in American English, British English or Greek. The chronicle's creator sets what's read by default (Storyteller, in character, out of character, dice) and each player can turn things off, with speed (0.75–2×) and volume.
- **Read along.** Lines are spoken sentence by sentence, so a long reply starts after its first sentence. The message being read is highlighted and followed, and the bar shows the sentence being said. "Read this" and "Read from here" on any message (long press on a phone), and a catch-up choice when you turn Listen on (last 3, last 10, from where you stopped). Dice are read as one sentence in your language.
- **Speak.** The mic in the message box records up to 3 minutes (per chronicle), with a large timer and a ring that pulses every 5 seconds and changes colour after each minute. Listen back with seek and speed, pick the language you spoke (🇬🇷 / 🇬🇧), transcribe, fix the text and send it in character, as a quote or out of character. Hold Space to talk on a computer, or use the phone's own dictation.
- **Voice messages for everyone.** Voice lines carry a mic every player sees and the recording plays from the chat. Recordings are kept for the chronicle's lifetime as Opus at 16 kbps, and deleted with their message or the chronicle (or all at once by the Storyteller).
- **Transcription that doesn't need the GPU.** TinyASR transcribes Greek and English on the CPU, so voice messages still work while the Storyteller's model fills the GPU. It notices when you speak the other language than the button says. Whisper can be added for an NVIDIA GPU (it's better in English), and Admin → AI system → Speech recognition picks the engine.
- **Transcript check.** The chronicle's names and a game glossary are given to the transcriber, [Laya-words](https://huggingface.co/somniusx/recmeets-laya-words) marks the words that were probably misheard, and Llama-Krikri fixes only those, keeping slang and swearing.
- **In your language.** Read and hear the chat in English or Greek whatever each player writes, with "Show original" under every translated line; speak Greek and send English. The translator keeps the chronicle's names untouched.
- **Greek names in English voices** are said the Greek way, not spelled letter by letter.

### Characters

- A character forge per edition: Classic with the Revised budgets (7/5/3, 13/9/5, virtues, 15 freebies), V5 in the corebook's order with all 16 clans, powers, rituals, predator types, Merits, Flaws and loresheets picked from a catalog built from the books (with short descriptions in English and Greek), a guided mode for new players, a check on the server, and creation rules each Storyteller sets per chronicle.
- Read-only sheets with trackers (Hunger, Willpower, Humanity), portraits, and one playing character per chronicle.
- Ghoul sheets for both editions, made from a vampire's sheet ("Add a ghoul retainer"): V5 retainers on the corebook's mortal templates or player ghouls by the Players Guide, with a level 1 power from the domitor and a Blood Bond (no blood pool, as in V5); Classic Revised ghouls by *Ghouls: Fatal Addiction*, with their Blood Pool. A ghoul follows its domitor, and the AI Storyteller knows about it.
- Character sheets export to PDF, V5 and Classic, ghouls included: a fillable version, and a print version without form fields that looks the same in every PDF viewer. Long backgrounds and notes continue on extra pages.
- Sheets lock after creation; later changes go through downtime requests the Storyteller approves.

### AI

- Roles instead of one model: English Storyteller, Greek Storyteller, chronicler, translator, utility and classifier, each set in the admin panel.
- English with Strata Qwen4-35B-A3B (about 155 tokens/s, a reply in about 2.7 s once loaded), Greek with `llama-krikri-8b-instruct`; the Storyteller answers in the player's language, and helper calls (dice, combat) go to the model of the table's language that's already loaded.
- Models load when they're needed and stop after a few idle minutes: llama-swap behind [opencode-local-gate](https://github.com/Somnius/opencode-local-gate) shares the GPU with other work on the same machine. LM Studio still works. Before and after numbers in [docs/LOCAL_GATE.md](docs/LOCAL_GATE.md).
- Long-term memory and rule-book search with multilingual `bge-m3` embeddings in ChromaDB.
- OOC rooms are moderated by the Laya classifier (trained locally from `ml/laya/`) or the loaded LLM; warnings and bans apply per chronicle.
- Optional cloud providers: an admin can add Anthropic or OpenAI API keys (stored encrypted, off by default).

### Gothic theme

- 97 original SVG glyphs and sigils, animated dice, fog, candle glow and blood effects on botches.
- An atmosphere setting per account: Full, Subtle or Off.
- A guided theme preview at `/showcase`.

### Security

- Rate limits and lockouts, 30-minute access tokens with refresh rotation and revocation, a password policy, a login audit.
- Log lines can't be forged: control characters in anything a client sends are escaped.
- gunicorn behind a web server with a strict Content-Security-Policy (nginx on Docker, Caddy on the native install); only the web server is reachable from the network, and it passes on the player's real address from a trusted proxy in front.
- See [SECURITY.md](SECURITY.md) and [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md).

### Admin

- Invite codes, all chronicles, users (bans, password resets), downtime requests, the moderation log.
- Logins & lockouts: lift a lockout by username or IP, and a paged login audit.
- Laya: label player chat and run an evaluation of the classifier against those labels ([docs/laya/](docs/laya/HOWTO.md)).
- AI system: models per role, cloud keys, embeddings and re-embedding, and the speech recognition engine.
- Backups: back up now, download and delete, plus a nightly backup on the native install; restore with `scripts/sr-backup.sh` ([docs/BACKUPS.md](docs/BACKUPS.md)).
- Site admins listed in `SR_AUTO_JOIN_USERS` join every new chronicle automatically (as "admin", never taking a player's seat).

---

## Quick start

You need Linux and an NVIDIA GPU (strongly recommended), plus one of two ways to run it:

- **Docker**: Docker with the Compose v2 plugin. The simplest if you already use Docker.
- **Native**: no Docker and no root, nothing installed system-wide. Everything runs as plain processes from one folder with its own Python, PostgreSQL, Redis and web server. Building it needs `uv`, `gh`, `curl`, `make`, a C compiler and Node 22 for the frontend (`cargo` is optional: without it TinyASR comes ready-made from the release). About 3.7 GB instead of 23 GB of images, and it starts in about 2 s. This is how my own site runs. See [docs/NATIVE.md](docs/NATIVE.md).

The models run outside both: [llama-swap](https://github.com/mostlygeek/llama-swap) behind [opencode-local-gate](https://github.com/Somnius/opencode-local-gate) (what I use, set up in [docs/LOCAL_GATE.md](docs/LOCAL_GATE.md)), or [LM Studio](https://lmstudio.ai/). The [Installation](https://github.com/Somnius/shadowrealms-ai/wiki/Installation) page in the wiki has every step in detail.

1. Clone the repository and create your config:

```bash
git clone https://github.com/Somnius/shadowrealms-ai.git
cd shadowrealms-ai
cp env.template .env
cp backend/invites.template.json backend/invites.json
python3 scripts/generate_secret_key.py
```

2. Edit `.env`: put your own keys in `FLASK_SECRET_KEY` and `JWT_SECRET_KEY`, and generate `POSTGRES_USER` and `POSTGRES_PASSWORD` ([how](docs/POSTGRESQL_ENV_SETUP.md)). Never keep the template values. On the native install, `native/setup.sh` (step 5) makes its own settings with fresh secrets in `~/.local/share/shadowrealms/settings.env` (the native `.env`, same keys), so edit that one after step 5 instead.
3. Edit the invite codes: replace the example codes with your own random ones and keep one admin code for yourself. Registration needs an invite code. Docker reads `backend/invites.json`, the native install `~/.local/share/shadowrealms/invites.json` (made in step 5).
4. The models: Krikri (`llama-krikri-8b-instruct`) for Greek, bge-m3 for embeddings, and an English model (Strata Qwen4-35B-A3B with the gate; any chat model works).
   - **With the gate:** set up llama-swap with the example config in opencode-local-gate, and put the settings block from [docs/LOCAL_GATE.md](docs/LOCAL_GATE.md#setup) in `.env` (or `settings.env`): `LM_STUDIO_URL` pointing at the gate, `LM_STUDIO_MODEL=strata-qwen4`, `LOCAL_GATE_SESSION`, `EMBEDDING_URL`, and the longer timeouts for a cold model load. Nothing is preloaded; each model loads on its first request.
   - **With LM Studio:** download and load them there:

```bash
lms server start
lms load llama-krikri-8b-instruct -y --context-length 32768   # 32k: ~12 GB VRAM; use 16384 on smaller cards
lms load text-embedding-bge-m3 -y
```

5. Start it.

   **Docker:**

```bash
./scripts/build-frontend.sh
./site.sh start
```

   **Native:**

```bash
(cd frontend && npm ci && npm run build)   # or ./scripts/build-frontend.sh if you have Docker
native/build.sh --voice     # the runtime in ~/.local/share/shadowrealms (drop --voice for no speech; --whisper adds Whisper for an NVIDIA GPU)
native/setup.sh             # settings with fresh secrets, an empty database, and the built frontend
./site.sh mode native       # make site.sh drive the native install
./site.sh start
```

   Moving an existing Docker install over instead: leave Docker running and use `native/setup.sh --from-docker .` with other ports, since Docker holds the defaults. It copies the settings, database, ChromaDB, voice clips and invite codes, and only reads the Docker install. The exact command is in [docs/NATIVE.md](docs/NATIVE.md#install).

   After that, `./site.sh start` is all you need, for either install; `./site.sh status`, `stop` and `logs` are there too, `./site.sh gui` opens a small window with all of it, and `./site.sh install-launcher` adds it to the app launcher. The native install never starts on its own; for Docker, `./site.sh autostart off` does the same. See [RUNNING.md](RUNNING.md).

6. Optional, for the voice: on Docker, set `SPEECH_SECRET` in `.env` and run `docker compose --profile voice up -d speech`. The native install starts the speech service on its own when it's built with `--voice` (a fresh `setup.sh` already set a `SPEECH_SECRET`; with `--from-docker` it keeps the one from `.env`). See [docs/VOICE.md](docs/VOICE.md).

7. Open http://localhost on Docker, or http://localhost:8080 on the native install (`SR_HTTP_PORT` in `settings.env`), register with your admin invite code (passwords need 12+ characters), create a chronicle, and type `/ai health` in its chat to check the models and ChromaDB.

Ollama is optional. On Docker, `llama3.2:3b` on Ollama is the last fallback and the default utility model while `OLLAMA_URL` is set (it is in the template); set it empty in `.env` and nothing uses it. The native install leaves it off unless `SR_OLLAMA_URL` is set in `settings.env`.

For development, `docker compose --profile dev up -d frontend` starts the live-reload frontend (on Docker: point nginx at it, see [docs/DOCKER_ENV_SETUP.md](docs/DOCKER_ENV_SETUP.md)), and `APP_SERVER=flask` with `FLASK_ENV=development` runs the Flask dev server instead of gunicorn. Don't use the dev server on anything reachable from outside.

## Models and hardware

| Role | Default | Where to change it |
|---|---|---|
| Storyteller and chronicler (English) | Strata Qwen4-35B-A3B (`strata-qwen4`) through the gate; with LM Studio, the model it has loaded | Admin, AI system, or `LM_STUDIO_MODEL` |
| Storyteller and chronicler (Greek) | `llama-krikri-8b-instruct`, then the English model as fallback | Admin, AI system, or `STORYTELLER_EL_MODEL` |
| Helper calls (dice, combat, slash helpers) | the Storyteller model of the table's language, already loaded | follows the two Storyteller roles |
| Utility (calls that ask for it by name) | the loaded model; `llama3.2:3b` on Ollama on Docker while `OLLAMA_URL` is set | Admin, AI system, or `UTILITY_PROVIDER` and `UTILITY_MODEL` |
| Classifier | Laya if its model is in `data/laya/model` (native: `SR_MODELS_DIR/laya/model`), otherwise the loaded model | Admin, AI system (also Typesafe Jev with a key) |
| Embeddings | bge-m3, on the CPU through llama-swap (or `text-embedding-bge-m3` in LM Studio) | `EMBEDDING_URL`, `EMBEDDING_MODEL` (the collections are re-embedded at the next start if the model changes) |
| Translator | `llama-krikri-8b-instruct` | Admin, AI system |
| Voices | Piper (English: lessac, ryan, alan, jenny, cori) and Pocket TTS Greek (kostas, spyros, eleni, athina; Piper rapunzelina as fallback) | the speech service, catalog in `speech/app/catalog.py` |
| Transcription | TinyASR on the CPU (Greek and English models); faster-whisper `large-v3-turbo` on the GPU as an extra; checked by Laya-words | Admin, AI system, Speech recognition; `VOICE_STT_MODEL`, `VOICE_TRANSCRIPT_CHECK` |

- It's developed on Linux with a 16 GB NVIDIA GPU (RTX 4080 SUPER) and 62 GB of RAM. Krikri takes about 6 GB of VRAM (7.7 GB in use with the desktop); Qwen4 takes nearly the whole card (15.5 GB in use) and about 52 GB of RAM in total while it's loaded, and stops after 5 idle minutes. Idle, with no model loaded, the whole site adds about 1 GB of RAM.
- With less hardware, use Krikri for both languages: set the English role to it in Admin, AI system.
- A Storyteller reply gets 45 seconds per model and 55 seconds in total before it falls back (`STORYTELLER_ATTEMPT_TIMEOUT`, `STORYTELLER_TIME_BUDGET`); with the gate, use 75 and 85, so a cold Qwen4 load (about 20 s) still fits.
- More in the wiki's [AI Models](https://github.com/Somnius/shadowrealms-ai/wiki/AI-Models) page and [docs/AI_SYSTEMS.md](docs/AI_SYSTEMS.md).

## Tech stack

| | |
|---|---|
| Voice | [Piper](https://pypi.org/project/piper-tts/) and [Pocket TTS](https://huggingface.co/myned-ai/pocket-tts-greek) for speech, [TinyASR](https://github.com/dkaraush/tinyasr) (CPU) and, as an extra, [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (GPU) for transcription, Laya-words on ONNX Runtime for the transcript check, FastAPI, Opus recordings |
| AI models | Strata Qwen4-35B-A3B for English and Llama-Krikri 8B for Greek, on [llama-swap](https://github.com/mostlygeek/llama-swap) behind [opencode-local-gate](https://github.com/Somnius/opencode-local-gate) or in [LM Studio](https://lmstudio.ai); bge-m3 embeddings; **Laya**, our own fine-tuned mmBERT chat classifier on ONNX Runtime (CPU); optional Anthropic / OpenAI / Typesafe Jev with an admin-set key |
| Memory and rules search | RAG on ChromaDB 1.5.9 with bge-m3 |
| Backend | Python 3.12, Flask 3.1 on gunicorn, PostgreSQL 16, Redis 7, server-sent events |
| Frontend | React 18, Vite 8, react-router 7, motion, i18next (English and Greek), DOMPurify, d3, own SVG design system |
| Infrastructure | Two installs from the same tree: native (uv-built Python 3.12 venvs, portable PostgreSQL 16 and Redis 7, Caddy, static ffmpeg, all under one folder, no root) or Docker Compose (nginx, NVIDIA container runtime for the monitor and the optional Whisper). `site.sh` drives either |
| Quality and security | GitHub Actions (pytest, Jest, ESLint, schema checks), CodeQL, Dependabot, branch protection |

The full list with versions, how Laya was trained, and how each release was built: [docs/TECH_STACK.md](docs/TECH_STACK.md).

---

## Documentation

- [RUNNING.md](RUNNING.md): starting, stopping and checking the site, and what to do after a reboot
- [SPEC.md](SPEC.md): the system specification: roles, rules, visibility, architecture, API and data model
- [docs/README.md](docs/README.md): index of everything in `docs/`
- [docs/TECH_STACK.md](docs/TECH_STACK.md): the AI models, technologies and tools used
- [docs/BACKUPS.md](docs/BACKUPS.md): backups from the admin panel, the nightly run and `scripts/sr-backup.sh` (including restore)
- [docs/NATIVE.md](docs/NATIVE.md): the native install without Docker: what replaces each container, how to install or move over, disk, start time and speed measured side by side
- [docs/LOCAL_GATE.md](docs/LOCAL_GATE.md): running the models through llama-swap and opencode-local-gate instead of LM Studio, with speed charts
- Wiki: [Installation](https://github.com/Somnius/shadowrealms-ai/wiki/Installation), [Configuration](https://github.com/Somnius/shadowrealms-ai/wiki/Configuration), [Rules Editions](https://github.com/Somnius/shadowrealms-ai/wiki/Rules-Editions), [AI Models](https://github.com/Somnius/shadowrealms-ai/wiki/AI-Models), [Architecture](https://github.com/Somnius/shadowrealms-ai/wiki/Architecture), [Security](https://github.com/Somnius/shadowrealms-ai/wiki/Security), [Troubleshooting](https://github.com/Somnius/shadowrealms-ai/wiki/Troubleshooting)
- [docs/CHANGELOG.md](docs/CHANGELOG.md): every release
- [docs/VOICE.md](docs/VOICE.md): listening, speaking, translation and the speech service; plan in [docs/ROADMAP_VOICE.md](docs/ROADMAP_VOICE.md)
- [docs/ROADMAP_CHRONICLE.md](docs/ROADMAP_CHRONICLE.md): next, "The chronicle so far"
- [docs/ROADMAP_v0.10.md](docs/ROADMAP_v0.10.md): the plan from v0.9.2 to v0.10
- [docs/ROADMAP_v0.9.md](docs/ROADMAP_v0.9.md): the v0.9 plan

---

## Contributing

Contributions are welcome. Read [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) first, and use [GitHub Issues](https://github.com/Somnius/shadowrealms-ai/issues) for bugs and feature ideas.

## Security

Please don't open a public issue for a vulnerability. Report it privately from the Security tab of this repository; [SECURITY.md](SECURITY.md) has the details.

## License

MIT, see [LICENSE](LICENSE).

## Credits

- Made with ❤️ for tabletop RPG games by **Lefteris Iliadis** ([Somnius](https://github.com/Somnius), @SomniusX).
- Greek Storyteller model: Llama-Krikri by ILSP. Embeddings: bge-m3 by BAAI.

## Disclaimer

Not affiliated with or endorsed by Paradox Interactive or White Wolf/Renegade; World of Darkness and Vampire: The Masquerade are their trademarks. All glyphs and sigils are original; no rulebook text is included — bring your own books.
