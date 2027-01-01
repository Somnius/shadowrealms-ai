# Architecture

How the parts of ShadowRealms AI fit together, for someone about to change the code. What the system must do is in [SPEC.md](../SPEC.md); this page is about how it does it. Checked against the code after 0.35.0 (December 2026).

## Processes

```mermaid
flowchart LR
  B[Browser] --> W[Web server<br/>Caddy or nginx]
  W -->|static files| F[Built frontend]
  W -->|/api| A[Backend<br/>Flask, gunicorn]
  A --> P[(PostgreSQL)]
  A --> R[(Redis)]
  A --> C[(ChromaDB)]
  A --> S[Speech service<br/>FastAPI]
  A --> G[Model server<br/>local gate + llama-swap,<br/>or LM Studio]
  A -.optional.-> X[Cloud models<br/>and voices]
  M[Monitor] -->|status file| A
```

| Process | Code | Job |
|---|---|---|
| Web server | `native/Caddyfile`, `nginx/nginx.conf` | Serves the build, forwards `/api`, sets security headers, passes on the player's address |
| Backend | `backend/` | The whole API. gunicorn, 2 workers with 48 threads each by default |
| PostgreSQL 16 | `backend/init_postgresql_schema.sql` | Everything that must last |
| Redis | `services/auth_security.py`, `services/app_security.py` | Login lockouts, rate limits, one-time stream tickets |
| ChromaDB | `services/vector_store.py`, `services/rag_service.py` | Vector memory and rule books |
| Speech | `speech/app/` | Text to speech, speech to text. Only the backend talks to it, with a shared secret |
| Monitor | `monitoring/monitor.py` | CPU/GPU use, which picks how long Storyteller replies may be |
| Model server | outside this repository | Chat models and embeddings over an OpenAI-style API ([LOCAL_GATE.md](LOCAL_GATE.md)) |

The two installs run the same code:

| | Native ([NATIVE.md](NATIVE.md)) | Docker ([DOCKER_ENV_SETUP.md](DOCKER_ENV_SETUP.md)) |
|---|---|---|
| Settings | `SR_HOME/settings.env`, turned into process environments by `native/render_env.py` | `.env`, passed on by `docker-compose.yml` |
| Data | `SR_HOME/data` | Docker volumes and `data/` |
| Backend code | this checkout | this checkout, mounted into the container |
| Frontend build | `SR_HOME/web` | `frontend/build` |
| Version shown by the API | `env.template` | `VERSION` in `.env` |
| Ollama | off unless `SR_OLLAMA_URL` is set | the last fallback for some jobs |

`SR_HOME` is `~/.local/share/shadowrealms` by default. The scripts in `native/` and `scripts/sr-backup.sh` read it, but `./site.sh` ignores it and reads `SR_NATIVE_HOME`. For a second install, call `native/sr-native.sh` with `SR_HOME` set. `SR_MODE` in `.env` tells `./site.sh` which install to drive.

## Start-up

`create_app()` in `backend/main.py` checks the secrets, sets up security, runs `init_db()` and `migrate_db()`, creates the AI service and registers the blueprints. gunicorn builds the app once in the master process and then forks, so threads can't start there. One worker starts the background jobs:

- rebuild ChromaDB collections if the embedding model changed
- delete voice clips that were recorded but never sent
- the chronicle writer (any worker that gets a request for one starts it too), and its nightly run
- the nightly backup (native install)

## A chat message, start to finish

1. The browser saves the player's line: `POST /api/campaigns/<id>/locations/<id>` (`routes/messages.py`).
2. A database trigger on `messages` updates the activity tables. Open event streams (`routes/events.py`) notice and send **ids only**. Each browser then fetches the messages through the normal route, so hidden rolls and closed rooms stay hidden.
3. The browser asks for a reply: `POST /api/ai/chat` (`routes/ai.py`). The backend checks membership, closed rooms and suspended characters, then closes its database connection.
4. In an OOC room the Storyteller stays quiet unless the text looks like in-character play. Elsewhere `_storyteller_reply` builds the prompt to fit the model's context: instructions, chronicle, story so far, character sheet, room, NPCs, room history, then vector memory and rule passages.
5. `services/ai_roles.py` picks the provider and model for the job and the reply language, and walks its fallback chain. With the local gate, the request may wait in line for the GPU.
6. Roll tags in the reply are resolved against the character sheet, and a reply cut by the token limit is trimmed to its last full sentence.
7. The backend records a one-time grant for exactly that text and returns it. The browser saves it as a Storyteller message, and the grant is used up. This stops a player from posting as the Storyteller.

If no model answers, the player gets a 503 with a fixed text, and nothing is saved.

The browser side of this is `frontend/src/features/chat/sendFlow.js`.

## AI jobs

Each job is a role with its own model and fallbacks, set in Admin → AI system or by environment variables:

| Role | Used for |
|---|---|
| `storyteller_en`, `storyteller_el` | Replies in English and in Greek |
| `chronicler_en`, `chronicler_el` | Writing "The chronicle so far" |
| `translator` | Chat lines into the other language |
| `classifier` | OOC and intent checks when the Laya classifier isn't used |
| `utility` | Short helper calls |

Cloud providers are off until an admin saves a key and picks one for a role. Details: [AI_SYSTEMS.md](AI_SYSTEMS.md).

## Where data lives

- **PostgreSQL** is the source of truth: users, chronicles, rooms, characters, messages, dice, chronicle chapters, downtime, settings and the audit logs.
- **ChromaDB** has one collection per kind of memory (chronicle, character, world, session, rules, messages) plus the rule books. Every memory entry carries a `campaign_id`; always filter by it. Rule books are shared per edition (`rule_books_classic`, `rule_books_v5`), except books attached to one chronicle (`rule_books_chronicle`), which need the same filter.
- **Redis** holds short-lived counters and one-time marks.
- **Files:** voice clips, the spoken-line cache, archives of deleted chronicles, invite codes.

A backup covers the database, ChromaDB, voice clips, archives and invite codes ([BACKUPS.md](BACKUPS.md)).

### Schema changes

There is no migration framework. `init_postgresql_schema.sql` is the full schema for a new install, and `migrate_db()` brings an older database to the same state every time the backend starts, through small `ensure_…` functions that check before they change anything. CI applies the SQL file, runs `migrate_db()` twice and fails on any difference.

## Sign-in and access

- A short access token in the `Authorization` header, and a refresh token in an HttpOnly cookie that changes at every use. Reusing an old one ends the session. The browser side is `frontend/src/app/http.js`.
- Site roles are `admin`, `helper` and `player`. The creator of a chronicle is its Storyteller. Who may do what is in [SPEC.md](../SPEC.md#2-users-and-roles).
- Event streams use a 60-second one-time ticket, because the browser can't send a header there.

The full model: [SECURITY_MODEL.md](SECURITY_MODEL.md).

## Where to change what

| You want to change | Start here | Also |
|---|---|---|
| An API route | `backend/routes/<area>.py` | logic in `services/`, a unit test, the access checks |
| The Storyteller's prompt | `_storyteller_reply` in `routes/ai.py`, `services/storyteller_prompt.py` | the token budget, both languages |
| Which model does a job | `services/ai_roles.py`, `services/ai_providers.py` | Admin → AI system, [AI_SYSTEMS.md](AI_SYSTEMS.md) |
| Classic dice | `services/wod_dice.py` | [dice-old-wod.md](dice-old-wod.md) |
| V5 dice | `services/v5_dice.py` | [dice-v5.md](dice-v5.md) |
| Character creation | `frontend/src/components/characterCreation/`, `frontend/src/characterSheet/` | the server check in `services/v5_chargen.py` (V5), [CHARACTER_SHEET_BLOCKS.md](CHARACTER_SHEET_BLOCKS.md) |
| Rules data | `docs/rules/*.json` | copy it to `frontend/src/rules/` |
| Chat screen | `frontend/src/features/chat/`, `features/play/` | live updates in `routes/events.py` |
| The chronicle so far | `services/chronicle_*.py`, `routes/chronicle.py` | [CHRONICLE.md](CHRONICLE.md) |
| Downtime | `routes/downtime.py`, `frontend/src/features/downtime/` | nothing may reach players before release |
| Voice | `routes/voice.py`, `services/voice_*.py`, `speech/app/` | [VOICE.md](VOICE.md) |
| Admin panel | `routes/admin.py`, `frontend/src/pages/admin/` | |
| Start, stop, install | `site.sh`, `native/` | test both installs, or say which one you didn't |
