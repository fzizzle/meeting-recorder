"""Speech-to-text engines.

Both engines decode one utterance at a time and return the same thing:
(segments, language_code). Segments are dicts with start/end (seconds,
relative to the utterance), text, avg_logprob and no_speech_prob.

* GpuEngine: whisper.cpp `whisper-server` built with Vulkan (runs on AMD/Intel/
  NVIDIA GPUs). The model stays loaded for the whole transcription.
* CpuEngine: faster-whisper (CTranslate2, int8) as a fallback.
"""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path

import numpy as np

SR = 16000

WHISPER_CPP_DIR = Path(os.environ.get("MEET_WHISPER_CPP", Path.home() / ".local/src/whisper.cpp"))

# whisper.cpp reports full language names; map the ones we are likely to allow.
LANG_NAMES = {
    "english": "en", "french": "fr", "spanish": "es", "german": "de", "italian": "it",
    "portuguese": "pt", "dutch": "nl", "arabic": "ar", "chinese": "zh", "japanese": "ja",
    "russian": "ru", "polish": "pl", "turkish": "tr", "korean": "ko", "hindi": "hi",
}


class EngineUnavailable(RuntimeError):
    pass


def _wav_bytes(pcm: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(pcm, -1.0, 1.0) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class GpuEngine:
    name = "GPU (whisper.cpp + Vulkan)"
    # The GPU is fast enough to decode every utterance separately, which keeps
    # languages from mixing inside one request.
    pack_short_utterances = False

    def __init__(self, model: str, langs: list[str], log_path: Path | None = None):
        self.langs = langs
        server = WHISPER_CPP_DIR / "build/bin/whisper-server"
        model_path = WHISPER_CPP_DIR / f"models/ggml-{model}.bin"
        if not server.exists():
            raise EngineUnavailable(f"{server} not found (run scripts/build-whisper-vulkan.sh)")
        if not model_path.exists():
            raise EngineUnavailable(
                f"{model_path} not found (run: sh {WHISPER_CPP_DIR}/models/download-ggml-model.sh {model})"
            )
        if not any((WHISPER_CPP_DIR / "build/bin").glob("libggml-vulkan.so*")):
            raise EngineUnavailable("whisper.cpp was built without Vulkan")

        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        log = open(log_path, "w") if log_path else subprocess.DEVNULL
        env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
        self.proc = subprocess.Popen(
            [str(server), "-m", str(model_path), "--host", "127.0.0.1", "--port", str(self.port),
             "-l", "auto", "-bs", os.environ.get("MEET_BEAM", "5"), "-t", "4"],
            stdout=log, stderr=subprocess.STDOUT, env=env,
        )
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise EngineUnavailable(f"whisper-server exited (code {self.proc.returncode})")
            try:
                urllib.request.urlopen(self.url + "/health", timeout=1)
                break
            except (urllib.error.URLError, ConnectionError, OSError):
                time.sleep(0.3)
        else:
            self.close()
            raise EngineUnavailable("whisper-server did not start within 120 s")
        if log_path and "ggml_vulkan" not in Path(log_path).read_text(errors="ignore"):
            # Started, but on CPU: no point, the CPU engine is faster there.
            self.close()
            raise EngineUnavailable("whisper-server found no Vulkan GPU")

    def _post(self, pcm: np.ndarray, language: str) -> dict:
        boundary = uuid.uuid4().hex
        fields = {
            "response_format": "verbose_json",
            "language": language,
            "no_language_probabilities": "true",
            "temperature": "0.0",
        }
        body = b"".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            for k, v in fields.items()
        )
        body += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="u.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode() + _wav_bytes(pcm) + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(
            self.url + "/inference", data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r)

    def decode(self, pcm: np.ndarray, prev_lang: str) -> tuple[list[dict], str]:
        multi = len(self.langs) > 1
        res = self._post(pcm, "auto" if multi else self.langs[0])
        lang = LANG_NAMES.get(str(res.get("language", "")).lower(), str(res.get("language", "")))
        if multi and lang not in self.langs:
            # Misdetected (short "ok" heard as Dutch, say): retry in the previous language.
            lang = prev_lang
            res = self._post(pcm, lang)
        elif not multi:
            lang = self.langs[0]
        segs = [
            dict(start=float(s["start"]), end=float(s["end"]), text=s["text"],
                 avg_logprob=float(s.get("avg_logprob", 0.0)),
                 no_speech_prob=float(s.get("no_speech_prob", 0.0)))
            for s in res.get("segments", [])
        ]
        # whisper.cpp can cut a segment mid-word ("récapit" + "ulatif"). A word
        # continuation has no leading space: glue it onto the previous segment.
        merged: list[dict] = []
        for s in segs:
            if merged and s["text"] and not s["text"][0].isspace():
                p = merged[-1]
                p["text"] += s["text"]
                p["end"] = s["end"]
                p["avg_logprob"] = min(p["avg_logprob"], s["avg_logprob"])
            else:
                merged.append(s)
        return merged, lang

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class _AllowedLanguages:
    """Wraps the CTranslate2 model so faster-whisper's language detection can
    only choose allowed languages, and remembers the choice."""

    def __init__(self, inner, langs: list[str]):
        self._inner = inner
        self._allowed = {f"<|{l}|>" for l in langs}
        self.last = langs[0]

    def detect_language(self, *args, **kwargs):
        results = self._inner.detect_language(*args, **kwargs)
        filtered = [[t for t in r if t[0] in self._allowed] or r for r in results]
        self.last = filtered[0][0][0][2:-2]
        return filtered

    def __getattr__(self, name):
        return getattr(self._inner, name)


class CpuEngine:
    name = "CPU (faster-whisper)"
    # Every utterance costs a full 30 s encoder pass on CPU, so glue tiny
    # fragments ("yeah", "ok") onto a neighbour to save time.
    pack_short_utterances = True

    def __init__(self, model: str, langs: list[str]):
        from faster_whisper import WhisperModel

        self.langs = langs
        threads = max(1, (os.cpu_count() or 2) // 2)
        self.model = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=threads)
        self.detector = None
        if len(langs) > 1:
            self.detector = _AllowedLanguages(self.model.model, langs)
            self.model.model = self.detector

    def decode(self, pcm: np.ndarray, prev_lang: str) -> tuple[list[dict], str]:
        multi = len(self.langs) > 1
        segs, _ = self.model.transcribe(
            pcm,
            language=None if multi else self.langs[0],
            beam_size=5,
            condition_on_previous_text=False,
            vad_filter=False,
        )
        out = [
            dict(start=s.start, end=s.end, text=s.text, avg_logprob=s.avg_logprob, no_speech_prob=s.no_speech_prob)
            for s in segs
        ]
        lang = self.detector.last if (multi and self.detector) else self.langs[0]
        return out, lang

    def close(self) -> None:
        pass


def open_engine(kind: str, model: str, langs: list[str], log_dir: Path) -> GpuEngine | CpuEngine:
    """kind: 'auto' (GPU, else CPU), 'gpu' or 'cpu'."""
    if kind in ("auto", "gpu"):
        try:
            return GpuEngine(model, langs, log_path=log_dir / "whisper-server.log")
        except EngineUnavailable as e:
            if kind == "gpu":
                raise
            print(f"  GPU engine unavailable ({e}); falling back to CPU.")
    return CpuEngine(model, langs)
