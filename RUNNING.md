# Running the site

How to start, stop and check ShadowRealms AI on the machine it runs on. For the first install (`.env`, invite codes, downloading the models, building the frontend) see the [README](README.md#quick-start).

## Docker or native

`./site.sh` drives one of two installs, picked by `SR_MODE` in `.env` (`./site.sh mode native` or `./site.sh mode docker`):

- **native**: no Docker at all. Everything runs as plain processes from `~/.local/share/shadowrealms` (built by `native/build.sh --voice`, set up by `native/setup.sh`), see [docs/NATIVE.md](docs/NATIVE.md). It starts only from `./site.sh start` or the launcher, never at boot. Its web server listens on `SR_HTTP_PORT` in `settings.env` (8080 by default). For port 80, set it to 80 and give the Caddy binary the right to bind it: `pkexec setcap cap_net_bind_service=+ep ~/.local/share/shadowrealms/runtime/bin/caddy` (again after every Caddy rebuild).
- **docker**: the containers below, as before.

The commands are the same for both. Stop one before starting the other when they'd share ports (Docker uses 80, 5000, 5432, 6379, 8000 and 5055).

## Starting it

```bash
./site.sh start
```

It does, in order:

1. The AI side:
   - **With the local gate** (`LOCAL_GATE_SESSION` set in `.env`, or in `settings.env` on the native install, see [docs/AI_SYSTEMS.md](docs/AI_SYSTEMS.md#local-gate-llama-swap-behind-opencode-local-gate-033)), nothing is preloaded: llama-swap loads each model on its first request and stops it after a few idle minutes. The script only checks that the gate answers.
   - **With LM Studio**, it starts the LM Studio server and loads `llama-krikri-8b-instruct` (32768 context) and `text-embedding-bge-m3`, unless they are already loaded. Use `./site.sh start --no-ai` to skip this, or `KRIKRI_CONTEXT=16384 ./site.sh start` on a smaller card.
2. Starts Docker if it is not running.
3. Starts every container: nginx, backend, PostgreSQL, Redis, ChromaDB, monitoring, and the speech container when `SPEECH_SECRET` is set in `.env`.
4. Waits until the backend is healthy, then prints what the site answers and whether the AI servers are up.

When it ends with `Site: http://localhost/ -> 200, backend v…` the site is up.

## Commands

| Command | What it does |
|---|---|
| `./site.sh start` | Start Docker and all containers and wait for the backend (with LM Studio: also start it and load its models). |
| `./site.sh start --no-ai` | The same without LM Studio. |
| `./site.sh stop` | Stop all containers. Nothing is deleted: the database and files stay in the Docker volumes and `data/`. |
| `./site.sh restart` | Stop, then start. |
| `./site.sh status` | The containers, the site's answer and the version, the AI servers, and the autostart setting. It does not wake Docker if Docker is off. |
| `./site.sh update` | Native install, after pulling new code: updates the runtime, builds the frontend and restarts. |
| `./site.sh logs` | Follow the logs of every container. `./site.sh logs backend` for one. Ctrl+C to leave. |
| `./site.sh autostart off` | The containers start only with `./site.sh start` (or the window below), never on their own. |
| `./site.sh autostart on` | The containers come back whenever Docker starts (the default). |
| `./site.sh gui` | A small window (zenity) with Start, Stop, Restart, Status, Open site and the autostart switch. |
| `./site.sh install-launcher` | Adds "ShadowRealms" to the app launcher; it opens the window. |

`./docker-up.sh` still works: it creates the `data/` folders and runs `docker compose up -d` (extra arguments pass through, e.g. `--build`).

## Autostart

Every container has `restart: ${SR_RESTART:-unless-stopped}` in `docker-compose.yml`.

- `autostart on` (`SR_RESTART=unless-stopped`): running containers come back as soon as Docker starts. Docker itself starts through its socket the first time anything runs a `docker` command (even `docker ps`), so after a reboot the site often comes back without you doing anything.
- `autostart off` (`SR_RESTART=no`): the containers never start on their own; the site is up only after `./site.sh start`. Use it when the machine is mainly a workstation and the site runs only when you want to play.

The switch saves `SR_RESTART` in `.env` and applies it to the existing containers at once (`docker update --restart`), so they keep running. The next `./site.sh start` recreates them once with the new setting; no data is lost. A container stopped with `./site.sh stop` stays stopped either way.

## When something is wrong

- **502 Bad Gateway:** nginx is up but the backend isn't answering yet. Wait for `./site.sh start` to finish, or check `./site.sh logs backend`.
- **No answer at all:** Docker or nginx is down. Run `./site.sh status`, then `./site.sh start`.
- **The site loads but the Storyteller doesn't answer:** the AI server is down. Run `./site.sh status`: with the local gate, `systemctl --user start llama-swap oc-gate`; with LM Studio, the model may not be loaded. In a chronicle chat, `/ai health` checks the AI servers and ChromaDB. The first message after a while can take ~30 s while the model loads.
- **After a code update:**
  - Native: `./site.sh update`. It runs `native/build.sh` (only what changed is installed), builds the frontend with `npm` into `~/.local/share/shadowrealms/web` and restarts. If the runtime or the frontend doesn't build, the site keeps running with the old frontend.
  - Docker (make a backup first, `./scripts/sr-backup.sh create`): set `VERSION` in your `.env` to the version in `env.template` (the site shows that number), then

    ```bash
    docker compose --profile dev build frontend     # the npm packages
    ./scripts/build-frontend.sh
    docker compose --profile voice up -d --build    # without --profile voice if you don't use the voices
    ```

    The database is brought up to date when the backend starts. Don't run these on a native install: they start containers beside it.
- **`data/` belongs to root (Docker):** Docker made the folders itself, on a first start with plain `docker compose up`. Backups and the voices then fail with "permission denied". Once: `sudo chown "$USER": data && sudo mkdir -p data/backups data/voice/cache && sudo chown "$USER": data/backups && sudo chown -R 1000:1000 data/voice/cache`.

## Starting at boot instead

With `autostart on` the containers already come back once Docker runs. To have Docker itself start at boot (not only on its first use), enable it once with `sudo systemctl enable docker.service`.
