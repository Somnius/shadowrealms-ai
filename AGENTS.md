# AGENTS.md

How to work in this repository. Written for coding agents, useful to anyone. It holds the rules and traps you can't guess from the code; details live in the linked documents.

If `data/local-keep/notes/AGENT_HANDOFF.md` exists, you are on the maintainer's own machine: read it next. It is not in Git, and its rules win over this file.

## What this is

A self-hosted web app for playing World of Darkness chronicles with an AI Storyteller, in English and Greek. Flask API, React (Vite) single-page app, PostgreSQL, Redis, ChromaDB, a separate speech service, and local language models. It installs two ways, and both are supported: **native** (plain processes, no Docker) and **Docker**.

Read in this order:

1. [SPEC.md](SPEC.md): what the system must do, roles, core concepts. Check a change against it. It describes 0.31, so [docs/CHANGELOG.md](docs/CHANGELOG.md) wins where they differ.
2. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): the processes, how a chat message travels, where data lives, where to change what.
3. [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md): project rules, tests, commits.
4. The document for the area you touch, from [docs/README.md](docs/README.md).

`docs/archive/` and `SHADOWREALMS_AI_COMPLETE.md` are history. Don't use them to learn how the app works now.

## Words

In the UI and docs a **chronicle** is a `campaign` in the API and database, and a **room** is a `location`. **Classic** is the oWoD Revised edition and **V5** is Vampire 5th edition; the edition is fixed when the chronicle is created. The **Storyteller** is the AI narrator, or the user who created the chronicle, depending on context.

## Where things are

| Path | What |
|---|---|
| `backend/routes/`, `backend/services/` | API blueprints, and the logic behind them |
| `backend/database.py`, `backend/init_postgresql_schema.sql` | Connections and migrations; the full schema |
| `frontend/src/features/`, `app/`, `design/`, `i18n/` | UI by area, app shell and session, design system, translations |
| `speech/` | Text to speech and speech to text, its own FastAPI service |
| `monitoring/` | Writes the CPU/GPU status file the backend reads |
| `books/`, `docs/rules/` | Rule-book importer; the rules as implemented |
| `ml/laya/` | The message classifier: training and runtime |
| `native/`, `docker-compose.yml`, `nginx/` | The two installs |
| `scripts/`, `site.sh` | Build, backup and release tools; start/stop |
| `tests/` | Old integration scripts. New tests don't go here |

## Commands

Python 3.12 and Node 22 are what CI uses. No database, Redis, AI or Docker is needed for these. Run them from the repository root.

```bash
# once: a test environment (temp/ is ignored by Git)
uv venv --python 3.12 temp/venv-test
VIRTUAL_ENV=$PWD/temp/venv-test uv pip install -r native/requirements-backend.txt pytest pyyaml pypdf pymupdf ruff fastapi python-multipart
(cd frontend && npm ci --no-audit --no-fund)

# the checks
temp/venv-test/bin/python -m pytest -q backend/tests/unit
temp/venv-test/bin/python -m pytest -q books/tests
(cd speech && ../temp/venv-test/bin/python -m pytest -q tests)
temp/venv-test/bin/ruff check --select E9,F63,F7,F82 backend monitoring books scripts tests
(cd frontend && npx jest --ci --maxWorkers=8)
(cd frontend && npm run lint)

# one test file
temp/venv-test/bin/python -m pytest -q backend/tests/unit/test_translation.py
(cd frontend && npx jest --ci --maxWorkers=8 src/features/chat)

# a frontend build that touches nothing live
(cd frontend && npx vite build --outDir ../temp/web-build --emptyOutDir)
```

While working, run the tests for what you changed. Run the full set once before you finish.

**What CI doesn't cover:** it never runs `speech/tests`, and a push that only touches `speech/`, `native/`, `ml/` or most of `docs/` doesn't start it at all. Run those checks yourself. The PostgreSQL schema check is the other way round: it runs in CI, or locally only with an empty PostgreSQL 16.

## Rules

1. **Every UI text exists in English and Greek.** Use `t('ns:key', 'English default')` and add the key to `frontend/src/i18n/locales/en` and `el`. A test fails otherwise. Error texts a player sees need the same care.
2. **A schema change goes in two places:** `backend/init_postgresql_schema.sql` and `migrate_db()` in `backend/database.py`. It must be safe to run on a database that already has data, and safe to run twice. Call every `ensure_…` helper from `migrate_db()`: one that is only called in a request runs its `ALTER TABLE` every time, and those locks have deadlocked the site before.
3. **Rules data is edited in `docs/rules/*.json`** and copied unchanged to `frontend/src/rules/`. A test compares the bytes.
4. **A new setting must reach both installs:** `docker-compose.yml`, `env.template` and `docs/DOCKER_ENV_SETUP.md`. On native, the backend gets every key of `settings.env`, except the ones `native/render_env.py` sets itself (ports, paths, database, Ollama, time zone, version). The speech service only gets `VOICE_*` and `GEMINI_*` and what that file names.
5. **A new backend package goes in both** `backend/requirements.txt` and `native/requirements-backend.txt`. If unit-tested code imports it, also add it to the `pip install` line of the `backend-unit` job in `.github/workflows/ci.yml`: CI installs a short list, not the requirements file. Speech packages go in `speech/requirements.txt`. Don't add a package for something the standard library or an installed package does.
6. **Check access on the server, every time.** Being signed in is not enough: check membership of the chronicle, closed rooms, hidden rolls, and Storyteller-only text. Reuse the helpers (`room_visible` in `routes/messages.py`, `services/location_access.py`, `user_can_access_campaign` in `services/dice_rolls.py`) instead of writing a new query.
7. **SQL values are bound parameters** (`%s`). Only fixed strings from the code may be formatted into a query.
8. **Never log or return secrets** (keys, tokens, invite codes, passwords). Put user text through `safe_log_value` before logging it. Don't return exception text to the browser.
9. **The server decides dice and Storyteller text.** The browser may only save a Storyteller line the backend just gave it (`services/assistant_grants.py`), and dice rows are posted by the dice API. Don't open a way around either.
10. **Don't hold a database connection while a model writes.** Replies take seconds to minutes. Close it first, as `ai_chat` does.
11. **AI output is untrusted text.** Validate JSON, language and roll tags, and keep a fallback for when no model answers.
12. **In the frontend,** call the API through `src/app/http.js` (it handles token refresh and rate limits) and build UI from `src/design/`. Never render user or AI text as HTML.
13. **No copyrighted material:** no book text, publisher logos or official art. Glyphs are original.
14. **Keep private things out of the repository:** no real server addresses, player data, `.env`, invite codes or database dumps.

## Traps

- **Both installs run code straight from this checkout** (native: `backend/`, `speech/`, `monitoring/`, `native/Caddyfile`; Docker mounts `backend/` and more). An edit or a branch switch can reach a running site, and is what it loads at its next start. Work in a `git worktree` when a site is installed from the checkout.
- **Never run `./site.sh`, `native/sr-native.sh` or `scripts/sr-backup.sh` from a worktree.** It has no `.env`, so `site.sh` and `sr-backup.sh` assume Docker there. `native/sr-native.sh start` would run the real site and its database on the worktree's code, migrations included.
- **`./site.sh`, `native/sr-native.sh` and `scripts/sr-backup.sh` act on the real site and its data.** `status`, `logs`, `list` and `verify` change no data; for anything else, know which install it hits. Restores replace the whole database.
- **The frontend isn't live until it's built:** `./site.sh update` on native (it also restarts the site), `./scripts/build-frontend.sh` on Docker.
- **Two gunicorn workers.** A module-level cache or lock exists once per worker. Shared state goes in PostgreSQL or Redis. Background jobs start in one worker only (`start_background_jobs` in `backend/main.py`). The app is built before the workers fork, so a thread, connection pool or client made at import time doesn't survive: create it on first use and check the process id, as `poll_db` in `backend/database.py` does.
- **Stored times are UTC.** Don't compare them with local time. The nightly chronicle run and the nightly backup go by local hours.
- **There are two kinds of ban.** An admin's site ban is on the user (`users.ban_type`, `ban_until`). The automatic out-of-character ban is per chronicle, in `campaign_bans`.
- **Greek needs its own check.** It takes more tokens than English, and case folding has the final sigma (ς/σ). Test with real Greek text, not just English.
- **The GPU holds one chat model at a time.** English and Greek use different models, so a needless switch costs a reload. `services/ai_roles.py` decides which model serves which job.
- **SQLite is only a leftover fallback.** Some routes don't work on it. PostgreSQL is the target.
- **Unit tests must not read a real `.env`.** `backend/tests/unit/conftest.py` sets `SR_NO_DOTENV`; keep it that way.
- **Some docs mention old versions on purpose.** Don't mass-replace version numbers; use `scripts/version-bump.sh`.

## Before you say it's done

- The tests for the change exist, and the full checks above pass.
- If it changes behaviour, you tried it in a running test copy of the app, or you say plainly that you didn't. A site with real players is not a test copy.
- `docs/CHANGELOG.md` has a line under `## [Unreleased]` if a player or admin would notice, and the matching document is updated.
- You report what you checked, what you couldn't check, and anything else you noticed but left alone.

Don't commit, push, merge, tag, release, deploy or touch live data unless you were asked to. Security problems are reported privately ([SECURITY.md](SECURITY.md)), never in a public issue.

Commits: as in [CONTRIBUTING.md](docs/CONTRIBUTING.md#commits-and-pull-requests), with one logical change each, the repository's configured Git identity, no tool trailers or "generated by" lines.
