"""Turns SR_HOME/settings.env (the native install's .env) into the environment files the
backend and speech processes are started with: run/backend.env and run/speech.env.

The Docker setup does the same in docker-compose.yml (environment: blocks); here the ports,
paths and host names are the native ones. Values are shell-quoted; nothing is printed.

    python native/render_env.py SR_HOME
"""
import os
import shlex
import sys

PORTS = {  # settings.env can override any of these
    "SR_HTTP_PORT": "8080",
    "SR_BACKEND_PORT": "5000",
    "SR_PG_PORT": "5432",
    "SR_REDIS_PORT": "6379",
    "SR_CHROMA_PORT": "8000",
    "SR_SPEECH_PORT": "5055",
}


def read_env(path):
    """KEY=VALUE lines, '#' comments; values are taken literally (like docker compose's .env)."""
    env = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key.startswith("export "):
                key = key[7:].strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            env[key] = value
    return env


def repo_version():
    """VERSION from the repo's env.template: the code that runs, not what settings.env was made from."""
    try:
        return read_env(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "env.template")).get("VERSION")
    except OSError:
        return None


def write(path, env):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for k, v in env.items():
            f.write(f"export {k}={shlex.quote(str(v))}\n")


def main(home):
    s = read_env(os.path.join(home, "settings.env"))
    ports = {k: s.get(k) or v for k, v in PORTS.items()}
    data, logs = os.path.join(home, "data"), os.path.join(home, "logs")
    models = s.get("SR_MODELS_DIR") or os.path.join(home, "models")

    backend = dict(s)
    backend.update({
        "APP_SERVER": "gunicorn",
        "FLASK_ENV": s.get("FLASK_ENV") or "production",
        "GUNICORN_BIND": f"127.0.0.1:{ports['SR_BACKEND_PORT']}",
        "DATABASE_TYPE": "postgresql",
        "DATABASE_HOST": "127.0.0.1",
        "DATABASE_PORT": ports["SR_PG_PORT"],
        "DATABASE_NAME": s.get("POSTGRES_DB", "shadowrealms"),
        "DATABASE_USER": s.get("POSTGRES_USER", "shadowrealms"),
        "DATABASE_PASSWORD": s.get("POSTGRES_PASSWORD", ""),
        "CHROMADB_HOST": "127.0.0.1",
        "CHROMADB_PORT": ports["SR_CHROMA_PORT"],
        "REDIS_HOST": "127.0.0.1",
        "REDIS_PORT": ports["SR_REDIS_PORT"],
        "SPEECH_HOST": "127.0.0.1",
        "SPEECH_PORT": ports["SR_SPEECH_PORT"],
        "LOG_FILE": os.path.join(logs, "backend-app.log"),
        "SR_STATUS_FILE": os.path.join(logs, "system_status.json"),
        "CHRONICLE_ARCHIVE_DIR": os.path.join(data, "chronicle_archive"),
        "LAYA_MODEL_DIR": s.get("LAYA_MODEL_DIR") or os.path.join(models, "laya", "model"),
        # the proxy in front is Caddy on this machine
        "FORWARDED_ALLOW_IPS": "127.0.0.1,::1",
        # settings.env is the whole config: never also read the repo's Docker .env (config.py)
        "SR_NO_DOTENV": "1",
        # backups from the admin panel and the nightly run (scripts/sr-backup.sh, docs/BACKUPS.md)
        "SR_HOME": home,
        "SR_BACKUP_MODE": "native",
        "SR_INVITES_FILE": os.path.join(home, "invites.json"),
        # No Ollama on the native install: nothing falls back to it and the utility role uses the
        # loaded model (docs/NATIVE.md). SR_OLLAMA_URL in settings.env brings it back.
        "OLLAMA_URL": s.get("SR_OLLAMA_URL", ""),
        # Stored times are UTC everywhere (Docker's containers ran in UTC): Python's clock and every
        # database session, whatever the host's zone is. The nightly backup still uses the host's
        # local hour (services/backups.py).
        "TZ": "UTC",
        "PGTZ": "UTC",
    })
    version = repo_version()
    if version:
        backend["VERSION"] = version
    if not backend["OLLAMA_URL"] and backend.get("UTILITY_PROVIDER", "ollama") == "ollama":
        backend["UTILITY_PROVIDER"], backend["UTILITY_MODEL"] = "lm_studio", ""
    write(os.path.join(home, "run", "backend.env"), backend)

    site = os.path.join(home, "runtime", "venv-speech", "lib", "python3.12", "site-packages", "nvidia")
    speech = {
        "SPEECH_SECRET": s.get("SPEECH_SECRET", ""),
        "SPEECH_HOST": "127.0.0.1",
        "SPEECH_PORT": ports["SR_SPEECH_PORT"],
        "VOICE_MODELS_DIR": s.get("VOICE_MODELS_DIR") or os.path.join(models, "voice"),
        "VOICE_CACHE_DIR": os.path.join(data, "voice-cache"),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "OMP_NUM_THREADS": "2",
        "LD_LIBRARY_PATH": ":".join(os.path.join(site, d, "lib") for d in ("cublas", "cudnn", "cuda_nvrtc")),
        "PATH": os.path.join(home, "runtime", "bin") + ":/usr/bin:/bin",
        "TZ": "UTC",
    }
    speech["HF_HOME"] = os.path.join(speech["VOICE_MODELS_DIR"], "hf")
    for k, v in s.items():  # VOICE_* and GEMINI_* settings pass through
        if k.startswith(("VOICE_", "GEMINI_")) and k not in speech:
            speech[k] = v
    write(os.path.join(home, "run", "speech.env"), speech)

    # the proxy in front of Caddy, if any (its X-Forwarded-For names the player)
    ports["SR_TRUSTED_PROXY"] = s.get("SR_TRUSTED_PROXY") or "127.0.0.1/32"
    write(os.path.join(home, "run", "ports.env"), ports)


if __name__ == "__main__":
    main(sys.argv[1])
