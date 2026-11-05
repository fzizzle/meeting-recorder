"""Local transcription of you.flac / them.flac with faster-whisper.

Speech is split at pauses (Silero VAD) into utterances of <= 20 s. Language
is detected per utterance and restricted to the allowed set (default en + fr),
so switching languages mid-meeting is transcribed in the language actually
spoken rather than translated. Speech Whisper skips is transcribed again.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

SR = 16000
PARAGRAPH_GAP_S = 4.0
MAX_PARAGRAPH_S = 60.0

TRACKS = (("you.flac", "You"), ("them.flac", "Them"))

# Phrases Whisper invents on silence/noise (mostly from subtitle training data).
HALLUCINATIONS = re.compile(
    r"(sous-titr|amara\.org|radio-canada|merci d'avoir regardé|"
    r"thanks for watching|thank you for watching)",
    re.IGNORECASE,
)
# Real in meetings too, so only dropped when Whisper itself doubts there was speech.
WEAK_HALLUCINATIONS = re.compile(r"^\W*(thank you|thanks|merci|you|bye|\.+)\W*$", re.IGNORECASE)


@dataclass
class Segment:
    start: float
    end: float
    speaker: str
    lang: str
    text: str


def load_audio(path: Path) -> np.ndarray:
    pcm = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path),
         "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
        capture_output=True, check=True,
    ).stdout
    audio = np.frombuffer(pcm, np.float32).copy()
    # Normalise: call audio is recorded after the volume knob and may be very quiet.
    if audio.size:
        peak = float(np.percentile(np.abs(audio), 99.9))
        if peak > 1e-4:
            audio = np.clip(audio * min(0.5 / peak, 100.0), -1.0, 1.0)
    return audio


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _is_junk(text: str, prev: str, no_speech_prob: float) -> bool:
    if not text or text == prev:
        return True
    if HALLUCINATIONS.search(text) and len(text) < 80:
        return True
    return bool(WEAK_HALLUCINATIONS.match(text)) and no_speech_prob > 0.4


class _AllowedLanguages:
    """Wraps the CTranslate2 model so Whisper's language detection (run on every
    ~30 s window when multilingual=True) can only choose allowed languages.
    Also remembers the last choice so segments can be labelled."""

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


def _suspicious(seg: Segment) -> bool:
    """A long segment with very little text usually means Whisper skipped or
    summarised speech (typically when a window mixes two languages)."""
    d = seg.end - seg.start
    return d > 8 and len(seg.text) / d < 4


def _speech_regions(audio: np.ndarray, min_silence_ms: int = 500, max_s: float = float("inf")) -> list[tuple[int, int]]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    regions = get_speech_timestamps(
        audio,
        VadOptions(min_silence_duration_ms=min_silence_ms, speech_pad_ms=200, max_speech_duration_s=max_s),
    )
    return [(r["start"], r["end"]) for r in regions]


def _utterances(audio: np.ndarray) -> list[tuple[int, int]]:
    """Split speech at pauses >= 0.4 s (speaker turns nearly always have one),
    so each piece is (almost always) a single language. Tiny fragments are
    attached to a neighbour to limit per-piece overhead."""
    out: list[list[int]] = []
    for a, b in _speech_regions(audio, min_silence_ms=400, max_s=20.0):
        if out and (out[-1][1] - out[-1][0]) / SR < 2.0 and (a - out[-1][1]) / SR < 1.0 and (b - out[-1][0]) / SR <= 20:
            out[-1][1] = b
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _uncovered(regions: list[tuple[int, int]], segs: list[Segment], offset: float = 0.0) -> list[tuple[int, int]]:
    """Speech (sample spans) that no segment covers, merged into spans of <= 25 s."""
    covered = sorted(((s.start - offset - 0.3) * SR, (s.end - offset + 0.3) * SR) for s in segs)
    holes: list[list[int]] = []
    for a, b in regions:
        pos = a
        for ca, cb in covered:
            if cb <= pos or ca >= b:
                continue
            if ca > pos:
                holes.append([pos, int(ca)])
            pos = max(pos, int(cb))
        if pos < b:
            holes.append([pos, b])
    holes = [h for h in holes if (h[1] - h[0]) / SR >= 1.5]
    merged: list[list[int]] = []
    for h in holes:
        if merged and (h[0] - merged[-1][1]) / SR < 1.0 and (h[1] - merged[-1][0]) / SR <= 25:
            merged[-1][1] = h[1]
        else:
            merged.append(h)
    return [(a, b) for a, b in merged]


class _Track:
    def __init__(self, model, audio: np.ndarray, speaker: str, langs: list[str]):
        self.model, self.audio, self.speaker, self.langs = model, audio, speaker, langs
        self.multi = len(langs) > 1
        self.detector = model.model if isinstance(model.model, _AllowedLanguages) else None
        self.prev_text = ""

    def _decode(self, audio: np.ndarray, offset: float, vad: bool, progress: bool = False):
        segs, _ = self.model.transcribe(
            audio,
            language=None if self.multi else self.langs[0],
            multilingual=self.multi,
            beam_size=5,
            condition_on_previous_text=False,
            vad_filter=vad,
            vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=200) if vad else None,
        )
        out: list[Segment] = []
        total = len(audio) / SR or 1.0
        t0 = time.monotonic()
        for s in segs:  # generator: decoding happens while iterating
            lang = self.detector.last if (self.multi and self.detector) else self.langs[0]
            text = _clean(s.text)
            if not (s.no_speech_prob > 0.8 and s.avg_logprob < -1.0) and not _is_junk(text, self.prev_text, s.no_speech_prob):
                self.prev_text = text
                out.append(Segment(round(offset + s.start, 2), round(offset + s.end, 2), self.speaker, lang, text))
            if progress:
                rate = s.end / max(time.monotonic() - t0, 1e-6)
                sys.stdout.write(f"\r  {self.speaker:<4} {min(100.0, 100 * s.end / total):5.1f}%  ({rate:4.1f}× realtime)\033[K")
                sys.stdout.flush()
        return out

    def span(self, a: int, b: int, depth: int = 0) -> list[Segment]:
        """Transcribe audio[a:b] on its own; recurse into any speech it skipped."""
        piece = self.audio[a:b]
        segs = self._decode(piece, a / SR, vad=False)
        good = [s for s in segs if not _suspicious(s)]
        if depth < 3 and good:
            for ha, hb in _uncovered(_speech_regions(piece), good, a / SR):
                if (ha, hb) != (0, len(piece)):
                    good += self.span(a + ha, a + hb, depth + 1)
        return good or segs

    def run(self) -> list[Segment]:
        pieces = _utterances(self.audio)
        total = sum(b - a for a, b in pieces) or 1
        done, t0 = 0, time.monotonic()
        out: list[Segment] = []
        for a, b in pieces:
            out += self.span(a, b)
            done += b - a
            rate = (done / SR) / max(time.monotonic() - t0, 1e-6)
            sys.stdout.write(f"\r  {self.speaker:<4} {100 * done / total:5.1f}%  ({rate:4.1f}× realtime)\033[K")
            sys.stdout.flush()
        sys.stdout.write("\n")
        return out


def transcribe_track(model, audio: np.ndarray, speaker: str, langs: list[str]) -> list[Segment]:
    return _Track(model, audio, speaker, langs).run()


def _ts(t: float, srt: bool = False) -> str:
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    if srt:
        return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int((s % 1) * 1000):03d}"
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d}"


def write_outputs(segments: list[Segment], out_dir: Path, duration: float) -> Path:
    segments.sort(key=lambda s: (s.start, s.speaker))

    # Paragraphs: merge consecutive segments from the same speaker.
    paras: list[Segment] = []
    for s in segments:
        p = paras[-1] if paras else None
        if p and p.speaker == s.speaker and s.start - p.end < PARAGRAPH_GAP_S and s.end - p.start < MAX_PARAGRAPH_S:
            p.text += " " + s.text
            p.end = s.end
            if s.lang not in p.lang.split("+"):
                p.lang += "+" + s.lang
        else:
            paras.append(Segment(**asdict(s)))

    langs = sorted({s.lang for s in segments})
    title = out_dir.name
    md = [
        f"# Meeting transcript — {title}",
        "",
        f"Duration: {_ts(duration)} · Languages: {', '.join(langs) or '—'} · "
        "Speakers: You = my microphone, Them = everyone else on the call",
        "",
    ]
    for p in paras:
        md.append(f"**[{_ts(p.start)}] {p.speaker}:** {p.text}")
        md.append("")
    md_path = out_dir / "transcript.md"
    md_path.write_text("\n".join(md))

    srt = []
    for i, s in enumerate(segments, 1):
        srt += [str(i), f"{_ts(s.start, True)} --> {_ts(s.end, True)}", f"{s.speaker}: {s.text}", ""]
    (out_dir / "transcript.srt").write_text("\n".join(srt))

    (out_dir / "transcript.json").write_text(
        json.dumps([asdict(s) for s in segments], ensure_ascii=False, indent=1)
    )
    return md_path


def transcribe_dir(out_dir: Path, model_name: str, langs: list[str]) -> Path:
    from faster_whisper import WhisperModel

    print(f"Loading model {model_name} …")
    threads = max(1, (os.cpu_count() or 2) // 2)
    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=threads)
    if len(langs) > 1:
        model.model = _AllowedLanguages(model.model, langs)

    t0 = time.monotonic()
    segments: list[Segment] = []
    duration = 0.0
    for fname, speaker in TRACKS:
        path = out_dir / fname
        if not path.exists() or path.stat().st_size == 0:
            print(f"  {speaker:<4} (no {fname}, skipped)")
            continue
        audio = load_audio(path)
        duration = max(duration, len(audio) / SR)
        segments += transcribe_track(model, audio, speaker, langs)

    md_path = write_outputs(segments, out_dir, duration)
    print(f"Transcribed {_ts(duration)} of audio in {_ts(time.monotonic() - t0)}")
    return md_path
