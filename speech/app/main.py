"""ShadowRealms speech service: TTS (Piper, Pocket TTS Greek) and STT (tinyasr, Whisper as an extra) as jobs.

Bound to 127.0.0.1; every call needs the X-Speech-Secret header (SPEECH_SECRET).
"""
import hmac
import logging
import os
import re
import shutil
import threading
import time
import uuid

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import audio, catalog, config, diskcache, gemini, textprep
from .check import LayaWords
from .cachekeys import tts_key
from .engines import PiperEngine, PocketEngine, TinyAsrEngine, WhisperEngine, gpu_free_mb
from .jobs import Lane
from .ttsrun import Runner
from .limits import Refused, check_lang, check_probe, check_size, check_text

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("speech")

TTS_DIR = os.path.join(config.CACHE_DIR, "tts")
CLIP_DIR = os.path.join(config.CACHE_DIR, "clips")
TMP_DIR = os.path.join(config.CACHE_DIR, "tmp")

piper, pocket, whisper, tinyasr = PiperEngine(), PocketEngine(), WhisperEngine(), TinyAsrEngine()
laya = LayaWords()
cloud_stats = gemini.Stats()


def _tts_paths(key):
    return os.path.join(TTS_DIR, key[:2], key + ".ogg"), os.path.join(TTS_DIR, key[:2], key + ".m4a")


# which engine answered, since the start (shown in Admin -> Speech recognition)
stt_counts = {"tinyasr": 0, "whisper": 0, "fallback": 0, "failed": 0, "switched": 0}
_counts_lock = threading.Lock()


def _count(key):
    with _counts_lock:
        stt_counts[key] += 1


def _whisper(p):
    return (*whisper.transcribe(p["ogg"], p["lang"], p.get("prompt"), words=bool(p.get("check"))), p["lang"])


def _tinyasr(p):
    return tinyasr.transcribe(p["ogg"], p["lang"], p.get("phrases"), p.get("threads"), p.get("beam"))


def transcribe(p):
    """(text, duration, words, language, engine, fallback): the engine the backend asked for.
    auto: tinyasr first (CPU, works while the GPU is full). Whisper, where it is installed, steps in
    when tinyasr is missing, fails, or hears nothing (and the retry is on). A Whisper that can't run
    (gpu_busy) keeps tinyasr's answer."""
    engine = p.get("engine") or config.STT_ENGINE
    if engine == "whisper":
        return (*_whisper(p), "whisper", None)
    if engine == "tinyasr":
        return (*_tinyasr(p), "tinyasr", None)
    if not tinyasr.available(p["lang"]):
        if not whisper.installed():
            raise Refused("stt_missing", "no speech recognition engine is installed")
        return (*_whisper(p), "whisper", None)  # plain Whisper, not a fallback
    try:
        got = _tinyasr(p)
    except Exception as e:  # noqa: BLE001
        if not whisper.installed():
            raise
        log.warning("tinyasr failed (%s), trying whisper", type(e).__name__)
        return (*_whisper(p), "whisper", "tinyasr_failed")
    if not got[0] and p.get("retry_empty", True) and whisper.installed():
        try:
            return (*_whisper(p), "whisper", "tinyasr_empty")
        except Exception as e:  # noqa: BLE001  GPU full or Whisper broken: tinyasr's empty answer stands
            log.info("whisper retry after an empty tinyasr answer failed (%s)", type(e).__name__)
    return (*got, "tinyasr", None)


def run_stt(p):
    try:
        text, dur, words, lang, engine, fallback = transcribe(p)
    except Exception:
        _count("failed")
        raise
    _count(engine)
    if fallback:
        _count("fallback")
    # lang: what it was written in; picked: the button (they differ when the detector was sure)
    out = dict(text=text, duration=round(dur, 2), clip=p["clip"], engine=engine, lang=lang, picked=p["lang"])
    if lang != p["lang"]:
        _count("switched")
    if fallback:
        out["fallback"] = fallback
    if p.get("check") and words:
        # Phase 6: the engine's words and Laya's flags; the backend asks Krikri to fix only those
        t0 = time.perf_counter()
        out["words"] = [w for w, _ in words]
        out["probs"] = [None if pr is None else round(pr, 3) for _, pr in words]
        out["suspects"] = laya.score(out["words"], [pr for _, pr in words], lang)
        out["check_ms"] = int((time.perf_counter() - t0) * 1000)
    return out


_evict_lock = threading.Lock()
_since_evict = [0]


def _evict_soon(every=20):
    """Check the cache cap after every 20 new lines (and at start): a walk of the cache is cheap."""
    with _evict_lock:
        _since_evict[0] += 1
        if _since_evict[0] < every:
            return
        _since_evict[0] = 0
    n = diskcache.evict_lru(TTS_DIR, config.TTS_CACHE_BYTES)
    if n:
        log.info("tts cache: %d old lines removed (cap %d bytes)", n, config.TTS_CACHE_BYTES)


def _local_engine(vid):
    engine = piper if catalog.VOICES[vid]["engine"] == "piper" else pocket
    if engine is pocket and not pocket.ok():  # waits for the warm-up load on the first Greek line
        raise RuntimeError("pocket tts not loaded")
    return engine


runner = Runner(TTS_DIR, TMP_DIR, _local_engine, cloud_stats, after_new=_evict_soon)
tts_lane = Lane("tts", config.TTS_QUEUE_MAX, runner.run_local)
cloud_lane = Lane("cloud", config.TTS_QUEUE_MAX, runner.run_cloud)  # 0.23: never blocks local lines
stt_lane = Lane("stt", config.STT_QUEUE_MAX, run_stt)

app = FastAPI(title="speech", docs_url=None, redoc_url=None, openapi_url=None)


def auth(x_speech_secret: str = Header(default="")):
    if not config.SECRET or not hmac.compare_digest(x_speech_secret.encode(), config.SECRET.encode()):
        raise HTTPException(status_code=401, detail="unauthorised")


@app.exception_handler(Refused)
def _refused(_req, e: Refused):
    status = 503 if e.code in ("gpu_busy", "queue_full") else 400
    return JSONResponse({"error": e.code, "detail": e.detail}, status_code=status)


def _idle_loop():
    while True:
        time.sleep(30)
        whisper.unload_if_idle()


def _remove(path):
    """Delete a file or folder; one that is already gone or can't be deleted is left."""
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
        return
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning("could not remove %s (%s)", os.path.basename(path)[:8], type(e).__name__)


@app.on_event("startup")
def _startup():
    for d in (TTS_DIR, CLIP_DIR, TMP_DIR):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(TMP_DIR):  # leftovers from a crash: folders and raw uploads
        _remove(os.path.join(TMP_DIR, f))
    diskcache.evict_lru(TTS_DIR, config.TTS_CACHE_BYTES)
    tts_lane.start()
    cloud_lane.start()
    stt_lane.start()
    threading.Thread(target=_idle_loop, daemon=True).start()
    threading.Thread(target=pocket.ok, daemon=True).start()  # warm Greek TTS in the background
    if laya.present():
        threading.Thread(target=laya.ok, daemon=True).start()  # transcript check model (CPU, small)


@app.get("/health", dependencies=[Depends(auth)])
def health():
    return dict(ok=True, stt=dict(loaded=whisper.loaded, whisper_installed=whisper.installed(), last_load_seconds=whisper.load_seconds,
                                  queue=stt_lane.depth(), vram_free_mb=gpu_free_mb(),
                                  vram_needed_mb=config.STT_VRAM_MB, idle_unload_s=config.STT_IDLE_SECONDS,
                                  tinyasr=tinyasr.status(), engine_default=config.STT_ENGINE, counts=dict(stt_counts)),
                tts=dict(queue=tts_lane.depth(), cloud_queue=cloud_lane.depth(), pocket_loaded=pocket._model is not None,
                         pocket_error=pocket.error, cache_bytes=diskcache.dir_bytes(TTS_DIR),
                         cache_cap_bytes=config.TTS_CACHE_BYTES),
                clips=dict(bytes=diskcache.dir_bytes(CLIP_DIR)),
                check=dict(present=laya.present(), loaded=laya._sess is not None, error=laya.error),
                cloud=cloud_stats.snapshot())


@app.get("/voices", dependencies=[Depends(auth)])
def voices():
    return dict(voices=[dict(v, available=(piper.available(v["id"]) if v["engine"] == "piper"
                                            else pocket.error is None))
                        for v in catalog.listing()],
                cloud_voices=gemini.listing(), cloud_models=list(gemini.MODELS),
                defaults={f"{l}-{a}": t for (l, a), t in catalog.DEFAULTS.items()})


class TTSReq(BaseModel):
    text: str
    lang: str
    voice: str | None = None
    gender: str | None = None
    accent: str | None = None
    role: str | None = None
    cloud: dict | None = None  # {tier: free|paid|own, model, key?}: Gemini for this line (0.23)


@app.post("/tts", dependencies=[Depends(auth)])
def tts(req: TTSReq):
    check_text(req.text, config.TEXT_MAX_CHARS)
    cloud = gemini.valid_cloud(req.cloud)
    local_voice = None if gemini.voice_name(req.voice) else req.voice  # a Gemini pick has no local twin
    try:
        vid = catalog.resolve(req.lang, local_voice, req.gender, req.accent, req.role,
                              pocket_ok=pocket.error is None)
    except ValueError as e:
        raise Refused(str(e))
    text = textprep.normalise(req.text, req.lang)
    check_text(text, config.TEXT_MAX_CHARS * 2)
    engine = catalog.VOICES[vid]["engine"]
    key = tts_key(engine, vid, text, config.TTS_BITRATE)
    if cloud:
        tier, model = cloud
        name = gemini.pick(req.voice, req.gender, req.role)
        gkey = tts_key("gemini", f"{model}/{name}", text, config.TTS_BITRATE)
        meta = dict(voice=gemini.PREFIX + name, key=gkey, provider="gemini", fallback_key=key)
        if os.path.exists(_tts_paths(gkey)[0]):
            diskcache.touch(_tts_paths(gkey)[0])
            return cloud_lane.add_done(dict(meta, cached=True))
        return cloud_lane.submit(dict(voice=meta["voice"], key=gkey, text=text,
                                    cloud=dict(tier=tier, model=model, name=name, key=gemini.own_key(req.cloud)),
                                    fallback=dict(voice=vid, key=key)), dict(meta, cached=False))
    meta = dict(voice=vid, key=key)
    if os.path.exists(_tts_paths(key)[0]):
        diskcache.touch(_tts_paths(key)[0])  # a hit is a use: keep it out of the next eviction
        return tts_lane.add_done(dict(meta, cached=True))
    return tts_lane.submit(dict(voice=vid, key=key, text=text), dict(meta, cached=False))


class KeyReq(BaseModel):
    key: str


@app.post("/cloud/check", dependencies=[Depends(auth)])
def cloud_check(req: KeyReq):
    """Whether Google accepts a player's own Gemini key: {ok: true} or {ok: false, error}."""
    try:
        gemini.check_key(req.key)
    except gemini.CloudError as e:
        return {"ok": False, "error": e.code}
    return {"ok": True}


@app.get("/tts/{job_id}", dependencies=[Depends(auth)])
def tts_status(job_id: str):
    job = tts_lane.get(job_id) or cloud_lane.get(job_id)
    if not job:
        raise HTTPException(404)
    return job


@app.get("/audio/{key}", dependencies=[Depends(auth)])
def tts_audio(key: str, fmt: str = "ogg"):
    if not key.isalnum() or fmt not in ("ogg", "m4a"):
        raise HTTPException(404)
    ogg, m4a = _tts_paths(key)
    path = ogg if fmt == "ogg" else m4a
    if not os.path.exists(ogg) or not os.path.exists(path):
        raise HTTPException(404)
    diskcache.touch(ogg)
    return FileResponse(path, media_type="audio/ogg" if fmt == "ogg" else "audio/mp4")


@app.delete("/audio/{key}", dependencies=[Depends(auth)])
def tts_audio_delete(key: str):
    """The backend removes a spoken line when its message is deleted (and no other message uses it)."""
    if not key.isalnum():
        raise HTTPException(404)
    for p in _tts_paths(key):
        if os.path.exists(p):
            os.remove(p)
    return {"ok": True}


@app.post("/stt", dependencies=[Depends(auth)])
def stt(file: UploadFile = File(...), lang: str = Form(...), max_seconds: int = Form(0),
        prompt: str = Form(""), check: int = Form(0), engine: str = Form(""), phrases: str = Form(""),
        threads: int = Form(0), beam: int = Form(0), retry_empty: int = Form(1),
        clip: str = Form("")):
    check_lang(lang)
    prompt = " ".join(prompt.split())[: config.PROMPT_MAX_CHARS]
    engine = engine or config.STT_ENGINE
    if engine not in config.STT_ENGINES:
        raise Refused("bad_engine", "auto, tinyasr or whisper")
    # the backend picks the id, so it can delete the file even when our answer never reaches it
    clip = clip or uuid.uuid4().hex
    if not re.fullmatch(r"[0-9a-f]{32}", clip):
        raise Refused("bad_clip_id")
    # tinyasr's bias: one name per line (at most 200, 8000 characters)
    names = [n.strip()[:80] for n in phrases.replace("\r", "").split("\n") if n.strip()][:200]
    limit = min(max_seconds, config.CLIP_MAX_SECONDS) if max_seconds > 0 else config.CLIP_MAX_SECONDS
    if stt_lane.q.full():
        raise Refused("queue_full")
    raw = os.path.join(TMP_DIR, clip + ".upload")
    ogg = os.path.join(CLIP_DIR, clip + ".ogg")
    try:
        n = 0
        with open(raw, "wb") as f:
            while chunk := file.file.read(1 << 16):
                n += len(chunk)
                if n > config.CLIP_MAX_BYTES:
                    raise Refused("too_large", f"max {config.CLIP_MAX_BYTES} bytes")
                f.write(chunk)
        check_size(n, config.CLIP_MAX_BYTES)
        dur = check_probe(audio.probe(raw), limit)
        audio.to_opus(raw, ogg, config.CLIP_BITRATE, max_seconds=limit)
        if dur is None:
            real = dur = audio.duration(ogg)
            if real > limit + 0.5:
                raise Refused("too_long", f"max {limit} s")
        return stt_lane.submit(dict(ogg=ogg, lang=lang, clip=clip, prompt=prompt, check=bool(check), engine=engine,
                                    phrases=names, threads=max(0, min(threads, 8)), beam=max(0, min(beam, 8)),
                                    retry_empty=bool(retry_empty)),
                               dict(clip=clip, duration=round(dur, 2)))
    except Exception:  # refused (the queue may have filled meanwhile): no recording stays
        _remove(ogg)
        raise
    finally:
        _remove(raw)


@app.get("/stt/{job_id}", dependencies=[Depends(auth)])
def stt_status(job_id: str):
    job = stt_lane.get(job_id)
    if not job:
        raise HTTPException(404)
    return job


@app.get("/clips/{clip}", dependencies=[Depends(auth)])
def clip_audio(clip: str, fmt: str = "ogg"):
    if not clip.isalnum() or fmt not in ("ogg", "m4a"):
        raise HTTPException(404)
    ogg = os.path.join(CLIP_DIR, clip + ".ogg")
    if not os.path.exists(ogg):
        raise HTTPException(404)
    if fmt == "m4a":
        m4a = ogg[:-4] + ".m4a"
        if not os.path.exists(m4a):  # AAC copy made on first request, kept beside the Ogg
            tmp = os.path.join(TMP_DIR, uuid.uuid4().hex + ".m4a")  # own file: two may ask at once
            try:
                audio.to_m4a(ogg, tmp)
                os.replace(tmp, m4a)
            finally:
                _remove(tmp)
        return FileResponse(m4a, media_type="audio/mp4")
    return FileResponse(ogg, media_type="audio/ogg")


@app.delete("/clips/{clip}", dependencies=[Depends(auth)])
def clip_delete(clip: str):
    if not clip.isalnum():
        raise HTTPException(404)
    for ext in (".ogg", ".m4a"):
        p = os.path.join(CLIP_DIR, clip + ext)
        if os.path.exists(p):
            os.remove(p)
    return {"ok": True}
