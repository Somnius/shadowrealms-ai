# Security model (v0.9 phase 5)

How sign-in, sessions, limits and the production server work for an instance that is reachable
from the internet (behind your own reverse proxy and domain). Testing practices are in
[SECURITY_AND_TESTING.md](SECURITY_AND_TESTING.md).

Sources used for the design: OWASP Authentication, Session Management, Password Storage and
JSON Web Token cheat sheets, OWASP ASVS v4 chapters 2 and 3, NIST SP 800-63B, the
Flask-JWT-Extended docs (blocklist and token revoking), the Flask-Limiter docs (deploying behind a
proxy), and gunicorn's settings reference.

## Request path and proxy trust

```
browser --https--> reverse proxy (TLS, HSTS)  --http--> nginx on this host (:80)
        --http--> gunicorn 127.0.0.1:5000 (backend)
```

- The reverse proxy appends the client address to `X-Forwarded-For`. A client can put anything in
  front of that, so only the **rightmost** entry the proxy added is trustworthy.
- The local nginx (`nginx/nginx.conf`) uses the realip module: `set_real_ip_from 127.0.0.1`,
  `real_ip_header X-Forwarded-For`, `real_ip_recursive on`. For public traffic `$remote_addr`
  becomes the real client; LAN clients that connect directly keep their own address.
  nginx then **overwrites** `X-Forwarded-For` with that one address (no appending) and sets
  `X-Forwarded-Proto` to `https` when the proxy says so.
- The backend trusts exactly **one** hop (`TRUSTED_PROXY_HOPS=1`, werkzeug `ProxyFix(x_for=1,
  x_proto=1)`), so `request.remote_addr` is the real client for rate limits, lockouts and the
  audit log.
- gunicorn binds to **127.0.0.1** only. Anything that could reach the backend port directly could
  send its own `X-Forwarded-For`. If the reverse proxy runs on another
  machine, put its address in `set_real_ip_from` and in the `$sr_forwarded_proto` map.

## Passwords

- Policy (`services/auth_security.py`, used by register, change-password and admin reset):
  at least 12 characters (`PASSWORD_MIN_LENGTH`, never below 10), at most 72 UTF-8 bytes
  (bcrypt's input limit: 72 Latin characters, about 36 Greek ones), not a known common password
  (`services/common_passwords.txt`, 2,300 entries of 10+ characters from SecLists), not the
  username or the email's local part, not the site name, not one repeated character.
  No composition rules, as NIST 800-63B advises.
- Storage: bcrypt cost 12 (`BCRYPT_ROUNDS`, never below 12; about 0.18 s per hash on this
  machine). A hash with a lower cost is rehashed transparently at the next successful login.
  bcrypt 5 raises on inputs over 72 bytes; the code truncates to 72 bytes when verifying (what
  older bcrypt versions did silently), so login never fails with a server error.
- No pre-hashing (OWASP warns about null bytes and password shucking).
- The welcome email no longer contains the password.

## Sign-in, user enumeration, brute force

- `POST /api/auth/login` answers every bad username or password with the same
  `401 {"error": "Invalid username or password.", "code": "INVALID_CREDENTIALS"}`. An unknown
  username still runs one bcrypt check against a dummy hash, so timing doesn't reveal which
  usernames exist. Only someone who sent the right password learns that an account is disabled
  (`403 ACCOUNT_DISABLED`).
- Failed attempts are counted in Redis (`srai:auth:*`, in-memory fallback per worker if Redis is
  down) under three rules, all time-limited, none permanent:

  | Rule | Counts failures of | First lock after | Lock length | Longest lock |
  |---|---|---|---|---|
  | account + IP | one username from one address | 5 | 30 s, doubling per further failure | 15 min |
  | account | one username from anywhere | 20 | 5 min, doubling | 15 min |
  | IP | any username from one address | 30 | 5 min, doubling | 30 min |
  | invite | wrong invite codes from one address | 5 | 10 min, doubling | 60 min |

  Counters are forgotten after an hour without a new failure (6 h for invites). Unknown usernames
  are counted the same way. A good password clears only the account+IP counter, so an attacker
  can't reset the wider counters by logging into an account of his own. While locked, the
  answer is `429 {"code": "LOGIN_LOCKED", "retry_after": <s>}` with a `Retry-After` header and
  the password is not checked at all. The account-wide rule is the trade-off OWASP describes:
  it slows distributed guessing, and someone hammering a username can keep that user out for at
  most 15 minutes at a time (unlock below). It doesn't apply to addresses the user signed in from
  before, nor to a password change, which needs a valid session.
- Usernames are 3-150 characters without spaces and unique whatever the letter case (Greek final sigma included), emails too; the
  same rules (`services/account_identity.py`) hold at registration and in both user-edit routes. The
  name and email of the archive account are reserved. Only admins edit other people's accounts.
- A temporary site ban ends by itself: the first sign-in after `ban_until` (or an admin opening the
  user list) switches the account back on. Permanent bans and accounts deactivated by an admin stay
  off until an admin lifts them.
- Invite codes: checked and claimed atomically (file lock on `backend/invites.json`, safe across
  gunicorn workers); a registration that fails afterwards gives the slot back. Wrong codes count
  towards the invite rule above and are logged; the admin alert email is sent as before.

### Unlocking an account or address

- Admin panel: **Admin › Logins & lockouts** (`/admin/security`) has an unlock form; a lockout
  row in the login audit there has an "Unlock…" button that fills it in.
- Admin API: `POST /api/admin/auth/unlock` with `{"username": "..."}` and/or `{"ip": "..."}`
  (logged in the moderation log as `auth_unlock`). `ip` must be one exact IPv4/IPv6 address;
  wildcards and ranges get a 400.
- Shell: `docker exec shadowrealms-ai-redis-1 redis-cli --scan --pattern 'srai:auth:*'` lists the
  keys; delete them with `redis-cli del <key>` (all of them: `... --scan --pattern 'srai:auth:*' |
  xargs -r docker exec -i shadowrealms-ai-redis-1 redis-cli del`). Usernames appear as a SHA-256
  prefix of the lowercased name, IPs in clear.
- Every lock expires by itself within the "longest lock" above.

## Sessions and tokens

- **Access token**: a JWT (HS256, `JWT_SECRET_KEY`, at least 32 characters or the server refuses
  to start in production) returned in the JSON body and sent as `Authorization: Bearer`.
  Lifetime `JWT_ACCESS_TOKEN_MINUTES`: 30 by default; the frontend refreshes expired tokens
  (see "Frontend changes").
- **Refresh token**: only in an `HttpOnly`, `SameSite=Strict` cookie `srai_refresh` with
  `Path=/api/auth` (`Secure` when the request came over https; `AUTH_COOKIE_SECURE=true|false`
  forces it). JavaScript can't read it, so an XSS can't steal a long-lived credential.
  Lifetime `JWT_REFRESH_TOKEN_DAYS` (14), and a login can't be stretched past
  `JWT_SESSION_MAX_DAYS` (30) of rotations; after that `/api/auth/refresh` answers 401.
- **Rotation with reuse detection**: `POST /api/auth/refresh` (JSON request, cookie) marks the
  presented refresh token used and returns a new access token plus a new cookie. Presenting an
  already used refresh token again means it was copied: the whole chain of that login is revoked
  and logged as `refresh_reuse`. A chain that a logout revoked while a refresh was running gets no
  new token. The endpoint needs `Content-Type: application/json`, which a
  cross-site form can't send without a CORS preflight; with `SameSite=Strict` this is CSRF-safe.
- **Revocation** (checked on every authenticated request through Flask-JWT-Extended's
  `token_in_blocklist_loader`, one indexed query over a small per-process connection pool):
  - every token carries `tv` = `users.token_version` at issue time;
  - a PostgreSQL trigger (`users_bump_token_version`) bumps `token_version` whenever the
    password hash or role changes or the account is deactivated or banned, from **any** code
    path (admin ban, admin reset-password, `PUT /api/users/<id>` with `is_active=false`,
    `DELETE /api/users/<id>`, scripts). A login-time rehash sets `srai.rehash` so it doesn't;
  - `POST /api/auth/logout` puts the access token's `jti` in `auth_revoked_tokens` (until it
    would have expired) and revokes the refresh chain from the cookie;
  - `POST /api/auth/logout-all` bumps `token_version` (every device);
  - `POST /api/auth/change-password` (`current_password`, `new_password`) ends all other
    sessions and returns fresh tokens for this one;
  - inactive or deleted users are rejected even with an otherwise valid token;
  - tokens issued before phase 5 have no `tv` and are rejected once (users sign in again).
  - If the database is unreachable during the check the API answers `503 UNAVAILABLE` (not 401),
    so a short outage doesn't log everybody out.
- JWT error bodies carry stable codes: `TOKEN_EXPIRED`, `TOKEN_REVOKED`, `TOKEN_INVALID`,
  `AUTH_REQUIRED` (all 401).
- The SSE stream (`/api/campaigns/<id>/events?ticket=`) uses a 60 s ticket that can only be
  obtained with a valid (non-revoked) access token. Tickets are single-use: each carries a random
  nonce that the stream claims in Redis (`srai:sse-ticket:<nonce>`, 120 s TTL; per-worker memory
  if Redis is down), so a ticket copied from a URL or log can't open a second stream (401).

## Rate limits

Flask-Limiter, Redis storage (`redis://localhost:6379`, keys `srai:rl*`), fixed windows, in-memory
fallback per worker if Redis is down (`swallow_errors`). All limits are in
`services/app_security.py` (`ROUTE_LIMITS`). "user" means the user id from a validly signed token,
else the client IP.

| Endpoint | Limit | Key |
|---|---|---|
| `POST /api/auth/login` | 10/min, 60/h | IP |
| `POST /api/auth/register` | 5/min, 20/h | IP |
| `POST /api/auth/refresh` | 30/min | IP |
| `POST /api/auth/change-password` | 5 per 15 min | user |
| `POST /api/auth/logout`, `logout-all` | 30/min, 10/min | user |
| `POST /api/campaigns/<id>/events/ticket` | 30/min | user |
| `POST /api/campaigns/<id>/locations/<id>` (post a message) | 60/min, 1000/h | user |
| every `POST /api/ai/*` and `POST .../roll/ai` | 12/min, 300/h | user |
| other dice `POST`s | 60/min | user |
| everything else | 600/min | user |
| `/health`, the SSE stream | none | |

A breach returns `429 {"error": "...", "code": "RATE_LIMITED", "retry_after": <s>}` with
`Retry-After` and `X-RateLimit-*` headers. `RATELIMIT_ENABLED=false` switches limits off (tests).

## Headers, CORS, errors

- Every response: `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`,
  `Cross-Origin-Resource-Policy: same-origin`. `/api/*` and `/health`: `Cache-Control: no-store`
  (unless a route sets its own, like the SSE stream), and JSON responses get
  `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`. `/api/auth/*` always
  gets `no-store` + `Pragma: no-cache`. HSTS and the page-level headers come from the reverse proxy.
- CORS: none by default (the browser talks to the same origin through nginx). `CORS_ORIGINS`
  (comma-separated) enables it for those origins only, without credentials. `*` is ignored.
- Errors: a catch-all handler logs the traceback and answers `500 {"error": "Internal server
  error", "code": "INTERNAL"}`; exception text never reaches the client. HTTP errors are JSON
  (`{"error": "Not Found", "code": "HTTP_404"}`). Several routes that returned `str(e)` (rule
  books, AI health, re-embed, health check, README) now return fixed messages.
- `MAX_CONTENT_LENGTH` 16 MB.

## Chronicle data: who reads what

- The chronicle writer's per-chronicle model override (Chronicle settings → The chronicle so far → Settings, 0.28): a site admin can route one chronicle's full chat, hidden rolls and closed rooms included, to a cloud provider. Only site admins can set, change or remove a cloud writer (`services/chronicle_settings.validate`); the Storyteller sees it locked with a warning that the chat leaves the server, and helpers never get the settings' writer model (`GET …/chronicle` sends them only the table-talk default).
- Campaign membership (creator, `campaign_players` roster member, or site admin) is required for
  messages, events/unread/roster, dice, and the room list / room details
  (`GET /api/campaigns/<id>/locations`, `GET /api/locations/<id>`; non-members get 403).
  Helper is `services/location_access.user_is_campaign_viewer`.
- Closed rooms (`locations.is_open = false`) are readable only by admins, helpers and the
  campaign's storyteller. `/unread` and the SSE stream only report rooms the viewer may read
  (`fetch_readable_location_ids`), so activity in a closed room doesn't leak through counters or
  "changed" events. The stream re-checks that set every 15 s (a room closed mid-stream stops
  being reported).
- SSE cost: a trigger on `messages` (INSERT/UPDATE/DELETE) bumps `campaign_activity.version`
  and the room's row in `campaign_location_activity` (`version`, `last_message_id`,
  `reset_version` for edits/deletes). Each stream polls the campaign row once a second with a
  connection borrowed from a small per-process pool (`SR_EVENTS_DB_POOL`, default 4 per gunicorn
  worker) and reads the room rows only when the version moved; streams don't hold a database
  connection between polls. Measured: 6 open streams added no connections beyond the pools
  (8 idle connections for 2 workers).
- Voice clips (0.18): uploads only from signed-in chronicle members, ≤ 8 MB (nginx on
  `/api/voice/clips` only, and Flask), an allow-list of audio types; the speech service probes the
  file with `ffprobe` before decoding (one audio stream, no video, known codec, ≤ 3 min), transcodes
  it to Ogg/Opus under a name from a random id, and deletes the raw upload in `finally`. A clip can
  be heard by whoever may read its message (`visible_message`, 404 both ways); before it is sent,
  only by its owner. Only its owner can attach it, once, to a message in the same room. Clips go
  with the message and with the chronicle; `VOICE_CLIPS_MAX_GB` caps the disk.
- The chronicle so far (0.24, [CHRONICLE.md](CHRONICLE.md)): the Storyteller, site admins and
  helpers who are members of the chronicle read and export it (only the Storyteller and admins start a run); players get 403 and outsiders 404.
  Lines given to the model never hold usernames. The player view (`?view=player`) has no
  Storyteller keys, no message ids, and checks rooms again when it is read.
- **The Storyteller's memory (0.29).** Every AI Storyteller reply's system prompt holds a block from the chronicle so far in the Storyteller view, hidden-roll notes and Storyteller-only paragraphs included (`services/chronicle_memory.py`). The system prompt is never sent to players (`/ai context`, which shows it, is admin-only and returns it as a private notice that is never saved to the room), and the block is headed as private memory never to be quoted or listed to players. The remaining risk is a jailbreak of the model; it is the same as for everything else in the prompt (NPC secrets) and `IN_WORLD_RULE` covers it. Hidden rolls in the room are not part of that: they are left out of the room history and the message memory a reply is built from, because the prompt tells the model to narrate roll results it sees. The Storyteller can turn it off per chronicle.
- **The AI routes follow the room rules.** `POST /api/ai/chat` and the member commands of `POST /api/ai/slash` (`/ai explain`) answer 403 `location_closed` for a closed room unless the caller is an admin, a helper or the Storyteller, and 404 for a room that is not an active room of the chronicle. `GET /api/ai/memory/:campaign` (every exchange with the Storyteller, all rooms) is for the chronicle's creator and site admins only; everyone else gets 404. `GET /api/ai/health`, `GET /api/ai/llm/status` and `POST /api/ai/llm/test` are for site admins; the 503 of the AI routes says which service is down without addresses or model names.
- **Archive on delete holds hidden rolls.** Deleting a chronicle first writes
  `data/chronicle_archive/<id>-<name>-<time>/` (`minutes.md`, `transcript.md` with every room and
  hidden rolls marked) and a `chronicle_archives` row; if that fails, nothing is deleted. The folder
  is created `0700` and is never served by nginx. Downloads (`/api/chronicle-archives/...`): site
  admins always, the chronicle's Storyteller (its creator) for 30 days whoever pressed delete, anyone else 404. The file's
  path comes from the index row (only `minutes` or `transcript` can be asked for, and the resolved
  path must stay inside the archive folder), never from the request. Archives stay until an admin
  deletes them, so a deleted chronicle's text is still on the server.

## Rule books API

`/api/rule-books/*` is admin only (`require_admin`, players get 403): `GET /status` and
`DELETE /<book_id>`. Until v0.10 every endpoint there only needed a login, so any player could
start `/process` (re-imported a PDF and duplicated its chunks) or read book text through
`/search` and `/context`. Those endpoints are gone; books are imported outside the app. The
campaign context endpoint (`POST /api/campaigns/<id>/context`, Storyteller, admins and member helpers) leaves
rule books out.
The Storyteller still quotes short rule-book passages in its replies, which is the point.

## Dice integrity

- Dice results in chat come from the server. `POST /roll`, `/roll/<id>/reroll` and `/rouse`
  with a `location_id` save the animation marker (with the `dice_rolls` id as `roll_id`) and the
  result line themselves, in the same transaction as the roll (`services/dice_chat.py`).
- `POST /api/campaigns/<c>/locations/<l>` refuses `ai_message_kind` values starting with
  `dice_animation`, `dice_roll` or `dice_rouse` from anyone but site admins (403). The old
  exemption that let any member post a dice marker as role `assistant` is gone
  (`services/assistant_grants.py`).
- Admin-posted markers (the admin-only `/ai roll` flow) must pass the marker key whitelist and
  get their timing clamped (`duration_ms` ≤ 8000, `started_at_ms` within ±60 s of server time),
  so a marker can't hold every client's dice overlay open or replay an old roll as new.
- Hidden rolls (`dice_*_hidden`) are returned only to admins, helpers and the storyteller; the
  unread marker (`read-state`) skips them for everyone else.
- `POST /api/campaigns/<c>/locations/<l>` takes `message_type` `ic`, `ooc` or `action`; `system` (a line shown without
  an author) only from site admins. A player's line is at most 8000 characters, a saved
  Storyteller reply 32000 (400 `message_too_long`), and a Storyteller line keeps no character id.
- Deleted rooms (`locations.is_active` false) answer 404 for reading, posting and read state.
- Uploaded portraits and avatars in chat rows are links (`GET /api/chat-images/<kind>/<id>?v=<md5>`),
  not image data. That route takes no session, because an `<img>` can't send one: the hash of the
  picture in the link is the key. PNG, JPEG, GIF, WebP, AVIF and BMP only (uploads too), never SVG
  (`services/chat_images.py`). Avatars and portraits are saved only as uploaded images
  (`data:image/...`): an address on another server would show that server the IP of everyone who
  sees the picture. The app doesn't load such an address if an older row still holds one.
- The chronicle's raw AI memory is not filtered by room, so it holds closed-room lines and
  hidden rolls. Reading it (`POST /api/campaigns/<id>/search` and `/context`,
  `GET /api/campaigns/<id>?context=1`) is for the storyteller, admins and helpers who are
  members of the chronicle; writing to it
  (`POST /api/campaigns/<id>/world` and `/interaction`, which feed every Storyteller prompt of
  the chronicle) is for the storyteller and admins. Other members get 403, outsiders 404. The app's screens
  use none of these routes.

## Audit log

`auth_events` (PostgreSQL): `login`, `login_failed` (with `known_user`), `lockout`,
`login_blocked`, `login_disabled`, `ban_expired`, `register`, `invite_invalid`, `logout`, `logout_all`,
`password_changed`, `password_change_failed`, `refresh_reuse`, with user id, username, IP and user
agent. Rows older than 180 days are pruned opportunistically. Admins read it in
**Admin › Logins & lockouts** or with
`GET /api/admin/auth-events?limit=100&offset=0[&user_id=][&username=][&event=][&ip=]`
(`username` is exact and case-insensitive; the answer is `{events, limit, offset, has_more}`).
Only the non-secret detail fields (`known_user`, `seconds`, `retry_after`, `role`) are returned;
refresh-token family ids and invite code prefixes stay in the database. Admin actions stay in
`user_moderation_log`.

## Log injection

Every log record goes through `backend/services/log_safety.py`: `install_log_sanitizer()` (run by
`Config.setup_logging()` and `gunicorn.conf.py`) wraps the log record factory, so CR, LF and other
control characters in a finished message become visible escapes (`\n`, `\x1b`, ...) for our
loggers, gunicorn's and libraries' alike. Tracebacks keep their line breaks, but the exception message inside one is escaped as a whole, so it can't start a fake line either. Fields passed with `extra={...}` are not escaped (nothing uses them). Call sites that log a
client-controlled value also wrap it in `safe_log_value()`, which is what CodeQL's
`py/log-injection` query recognises.

## Production server

`APP_SERVER=gunicorn` (default in docker-compose) runs `gunicorn -c gunicorn.conf.py wsgi:app`;
`APP_SERVER=flask` (with `FLASK_ENV=development`) runs the old dev server with auto-reload.

| Setting | Value | Why |
|---|---|---|
| `bind` | `127.0.0.1:5000` (`GUNICORN_BIND`) | only nginx may connect (proxy trust) |
| `worker_class` | `gthread` | SSE streams and Storyteller replies hold a thread for up to ~55 s |
| `workers` | 2 (`GUNICORN_WORKERS`) | |
| `threads` | 48 per worker (`GUNICORN_THREADS`) | 20 SSE streams + 28 for normal requests |
| `SR_EVENTS_MAX_STREAMS` | 20 per worker (4 per user per worker) | streams can never take every thread |
| `timeout` | 120 s | for gthread this is the worker heartbeat, not a request limit |
| `graceful_timeout` | 30 s | open streams are cut on restart; the browser reconnects |
| `keepalive` | 5 s | |
| `preload_app` | true | `create_app()`/`migrate_db()` run once in the master |
| `max_requests` | 0 | no recycling (would drop streams) |
| access log | stdout, path without query string | SSE tickets never land in logs |

Background jobs (RAG re-embed) are started in the first worker after the fork
(`post_fork`), not in the preloading master: threads don't survive `fork()`. The re-embed takes a
PostgreSQL advisory lock anyway. The Laya classifier is loaded lazily on first use in each worker
(never in the master): measured about 126 MB RSS for the master and about 690 MB per worker with
Laya loaded; the first classification in a worker takes about 1.6 s, later ones about 230 ms. Docker's health check (`curl localhost:5000/health`) works because
the backend container uses the host network.

## Settings reference

| Variable | Default (compose) | Meaning |
|---|---|---|
| `APP_SERVER` | `gunicorn` | or `flask` (dev server) |
| `FLASK_ENV` | `production` | `development` skips the secret-strength check |
| `JWT_ACCESS_TOKEN_MINUTES` | 30 | access token lifetime |
| `JWT_REFRESH_TOKEN_DAYS` | 14 | refresh token lifetime |
| `JWT_SESSION_MAX_DAYS` | 30 | absolute limit of one login's refresh chain |
| `BCRYPT_ROUNDS` | 12 | 12-16 |
| `PASSWORD_MIN_LENGTH` | 12 | never below 10 |
| `CORS_ORIGINS` | empty | extra allowed origins |
| `TRUSTED_PROXY_HOPS` | 1 | proxies in front of gunicorn that set `X-Forwarded-*` |
| `RATELIMIT_ENABLED` | true | |
| `RATELIMIT_STORAGE_URI` | `redis://REDIS_HOST:REDIS_PORT/0` | |
| `AUTH_COOKIE_SECURE` | auto | `true`/`false` to force the refresh cookie's `Secure` flag |
| `GUNICORN_*` | see table above | |
| `SR_EVENTS_DB_POOL` | 4 | PostgreSQL connections per worker for SSE polling |

## Frontend changes (done in v0.9.0)

The list below was the plan for the frontend once the backend changes above landed. All of them
are done:

1. **Refresh on 401**: `frontend/src/app/http.js` calls `POST /api/auth/refresh` once on
   `TOKEN_EXPIRED`, retries the request, and shares one refresh between callers and tabs (Web
   Locks). A refused refresh ends the session locally.
2. **Logout calls the server**: `AuthContext.jsx` posts to `/api/auth/logout` or, for "Sign out
   everywhere" in the user menu, `/api/auth/logout-all`.
3. **429 and 503 don't log out**: they become a translated message with the wait time.
4. **Login/register**: the server's `error` is shown and the password policy codes are mapped to
   translated messages (`features/auth/PasswordRules.jsx`).
5. **Change password**: in the profile page (`POST /api/auth/change-password`).
6. **Admin panel**: done in v0.10, **Admin › Logins & lockouts** (`/admin/security`): unlock
   form plus a filtered, paged login audit.
7. **Shorter access tokens**: done. `JWT_ACCESS_TOKEN_MINUTES` defaults to 30 in the code and in
   `docker-compose.yml`.
8. **Content-Security-Policy**: nginx sends a strict CSP with the production build (scripts only
   from the site), see `nginx/nginx.conf`.
