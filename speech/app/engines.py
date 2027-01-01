"""Model owners. Only this module loads models; each engine is used by one worker thread."""
import gc
import logging
import os
import subprocess
import threading
import time
import wave

from . import config
from .catalog import VOICES
from .limits import Refused

log = logging.getLogger("speech.engines")
POCKET_REPO = "myned-ai/pocket-tts-greek"


class PiperEngine:
    def __init__(self):
        self._voices = {}

    def available(self, vid):
        return os.path.exists(os.path.join(config.MODELS_DIR, "piper", vid + ".onnx"))

    def synth(self, vid, text, wav_path):
        from piper import PiperVoice
        if vid not in self._voices:
            self._voices[vid] = PiperVoice.load(os.path.join(config.MODELS_DIR, "piper", vid + ".onnx"))
        with wave.open(wav_path, "wb") as wf:
            self._voices[vid].synthesize_wav(text, wf)


class PocketEngine:
    """Pocket TTS Greek on the CPU, one thread (the library sets it on import)."""

    def __init__(self):
        self._model = None
        self._states = {}
        self._lock = threading.Lock()
        self.error = None

    def ok(self):
        with self._lock:  # a line that comes in during the warm-up load waits for it
            if self._model is None and self.error is None:
                try:
                    from pocket_tts import TTSModel
                    self._model = TTSModel.load_model(config=f"hf://{POCKET_REPO}/greek.yaml")
                except Exception as e:  # model missing or broken: Greek falls back to Piper
                    self.error = repr(e)
                    log.exception("pocket tts failed to load")
            return self._model is not None

    def synth(self, vid, text, wav_path):
        import scipy.io.wavfile as wf
        name = vid.split("-", 1)[1]
        if name not in self._states:
            self._states[name] = self._model.get_state_for_audio_prompt(
                f"hf://{POCKET_REPO}/voices/{name}.wav")
        audio = self._model.generate_audio(self._states[name], text)
        audio = audio.numpy() if hasattr(audio, "numpy") else audio
        wf.write(wav_path, self._model.sample_rate, audio)


def gpu_free_mb():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10)
        return int(r.stdout.strip().splitlines()[0])
    except Exception:
        return None


class WhisperEngine:
    """Lazy load, idle unload, free-VRAM gate before every load."""

    def __init__(self):
        self._model = None
        self._lock = threading.Lock()
        self.last_used = 0.0
        self.load_seconds = None

    def installed(self):
        """The packages and the model are there (Whisper is an optional extra)."""
        import glob
        import importlib.util
        root = os.path.join(config.MODELS_DIR, "faster-whisper")
        name = config.STT_MODEL.rsplit("/", 1)[-1]
        # faster-whisper's short names: "large" is large-v3, "distil-x" is ...distil-whisper-x
        pattern = "*" + glob.escape({"large": "large-v3"}.get(name, name))
        if name.startswith("distil-"):
            pattern = f"*distil*{glob.escape(name[len('distil-'):])}*"
        have = os.path.isdir(config.STT_MODEL) or glob.glob(
            os.path.join(root, f"models--{pattern}", "snapshots", "*", "model.bin"))
        return bool(have) and importlib.util.find_spec("faster_whisper") is not None

    @property
    def loaded(self):
        return self._model is not None

    def _load(self):
        free = gpu_free_mb()
        if free is None or free < config.STT_VRAM_MB:
            raise Refused("gpu_busy", f"free VRAM {free} MB, need {config.STT_VRAM_MB} MB")
        from faster_whisper import WhisperModel
        t0 = time.perf_counter()
        self._model = WhisperModel(config.STT_MODEL, device="cuda", compute_type=config.STT_COMPUTE,
                                   cpu_threads=4, local_files_only=True,
                                   download_root=os.path.join(config.MODELS_DIR, "faster-whisper"))
        self.load_seconds = time.perf_counter() - t0
        log.info("whisper loaded in %.1fs", self.load_seconds)

    def transcribe(self, path, lang, prompt=None, words=False):
        """(text, duration, words): words are (word, probability) as Whisper wrote them.
        prompt: the chronicle's names and a short glossary (initial_prompt), only a bias."""
        # words: word timestamps (and so per-word probabilities) only when the check wants them
        with self._lock:
            if self._model is None:
                if not self.installed():
                    raise Refused("whisper_missing", "Whisper is not installed in the speech service")
                self._load()
            self.last_used = time.time()
            segs, info = self._model.transcribe(
                path, language=lang, beam_size=5, vad_filter=True,
                condition_on_previous_text=False, no_speech_threshold=0.6,
                initial_prompt=prompt or None, word_timestamps=bool(words))
            kept = [s for s in segs if s.no_speech_prob < 0.8]
            text = " ".join(s.text.strip() for s in kept).strip()
            words = [(w.word.strip(), float(w.probability)) for s in kept for w in (s.words or []) if w.word.strip()]
            self.last_used = time.time()
            return text, info.duration, words

    def unload_if_idle(self):
        with self._lock:
            if self._model is not None and time.time() - self.last_used > config.STT_IDLE_SECONDS:
                self._model = None
                gc.collect()
                log.info("whisper unloaded after idle")
                return True
        return False



class TinyAsrEngine:
    """tinyasr on the CPU (speech/tinyasr): one process per recording, so nothing stays in memory
    between clips; the model loads in ~0.15 s. Gives words and times, but no per-word confidence.
    Its language detector listens first: a clip surely in the other language is written in that one."""

    def __init__(self):
        self.last_seconds = None

    def _bin(self):
        import shutil
        return shutil.which(config.TINYASR_BIN) or (config.TINYASR_BIN if os.path.isfile(config.TINYASR_BIN) else None)

    def model(self, lang):
        name = config.TINYASR_MODELS.get(lang)
        return os.path.join(config.TINYASR_DIR, name) if name else None

    def available(self, lang):
        m, vad = self.model(lang), os.path.join(config.TINYASR_DIR, "silero_vad.onnx")
        return bool(self._bin() and m and os.path.exists(m) and os.path.exists(vad))

    def status(self):
        return dict(binary=bool(self._bin()),
                    langs=[l for l in config.TINYASR_MODELS if self.available(l)],
                    detector=os.path.exists(os.path.join(config.TINYASR_DIR, config.TINYASR_LID)),
                    last_seconds=self.last_seconds)

    def transcribe(self, path, lang, phrases=None, threads=None, beam=None):
        """(text, duration, words, language): words are (word, None), tinyasr gives no confidence;
        language: the one it was written in, which is not `lang` when the other was surely spoken."""
        import json
        import tempfile
        if not self.available(lang):
            raise Refused("tinyasr_missing", f"no tinyasr binary or model for {lang}")
        threads = max(1, min(int(threads or config.TINYASR_THREADS), 8))
        beam = max(1, min(int(beam or config.TINYASR_BEAM), 8))
        t0 = time.perf_counter()
        pcm = subprocess.run(["ffmpeg", "-v", "error", "-threads", "2", "-i", path, "-ac", "1", "-ar", "16000",
                              "-f", "f32le", "-"], capture_output=True, timeout=120)
        if pcm.returncode != 0:
            raise RuntimeError("ffmpeg could not decode the clip")
        cmd = [self._bin(), "--vad", os.path.join(config.TINYASR_DIR, "silero_vad.onnx"),
               "--lang", lang, "--threads", str(threads), "--beam", str(beam)]
        for code in config.TINYASR_MODELS:
            if self.available(code):
                cmd += ["--model", f"{code}={self.model(code)}"]
        lid = os.path.join(config.TINYASR_DIR, config.TINYASR_LID)
        if os.path.exists(lid):
            cmd += ["--lid", lid]
        tmp = None
        try:
            if phrases:
                tmp = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
                kept, size = [], 0
                for p in (p.strip() for p in phrases if p and p.strip()):
                    size += len(p) + 1
                    if size > 8000:
                        break
                    kept.append(p)
                tmp.write("\n".join(kept))
                tmp.close()
                cmd += ["--phrases", tmp.name]
            audio_s = len(pcm.stdout) / 4 / 16000
            r = subprocess.run(cmd, input=pcm.stdout, capture_output=True, timeout=max(60, 4 * audio_s))
        finally:
            if tmp:
                os.remove(tmp.name)
        if r.returncode != 0:
            raise RuntimeError("tinyasr failed: " + r.stderr.decode(errors="replace")[-200:])
        out = json.loads(r.stdout)
        self.last_seconds = round(time.perf_counter() - t0, 3)
        words = [(w[0], None) for w in out.get("words") or [] if str(w[0]).strip()]
        return out.get("text", "").strip(), float(out.get("audio_s") or audio_s), words, out.get("lang") or lang


def voice_ready(vid, piper, pocket):
    meta = VOICES[vid]
    return piper.available(vid) if meta["engine"] == "piper" else pocket.ok()
