"""Local transcription of you.flac / them.flac.

Speech is split at pauses (Silero VAD) into utterances of <= 20 s and each
utterance is decoded on its own, so its language is detected on its own and
restricted to the allowed set (default en + fr). A language switch between
speakers is therefore transcribed in the language spoken, not translated.
Speech that Whisper skips inside an utterance is decoded again separately.

The engine is whisper.cpp on the GPU (Vulkan) when available, else
faster-whisper on the CPU; see engines.py.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

from . import notes as notes_mod
from .engines import SR, open_engine
from .notes import Note

PARAGRAPH_GAP_S = 4.0
MAX_PARAGRAPH_S = 60.0
MAX_UTTERANCE_S = 20.0

TRACKS = (("you.flac", "You"), ("them.flac", "Them"))

# Phrases Whisper invents on silence/noise (mostly from subtitle training data).
HALLUCINATIONS = re.compile(
    r"(sous-titr|amara\.org|radio-canada|merci d'avoir regardé|"
    r"thanks for watching|thank you for watching|\[(music|musique|blank_audio)\]|\(music\))",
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


def _is_junk(text: str, prev: str, seg: dict) -> bool:
    if not text or text == prev:
        return True
    if HALLUCINATIONS.search(text) and len(text) < 80:
        return True
    if seg["no_speech_prob"] > 0.8 and seg["avg_logprob"] < -1.0:
        return True
    if WEAK_HALLUCINATIONS.match(text) and seg["no_speech_prob"] > 0.4:
        return True
    # Very short, low-confidence lines ("I don't know." out of noise).
    return len(text.split()) <= 3 and seg["avg_logprob"] < -1.0 and seg["no_speech_prob"] > 0.3


def _suspicious(seg: Segment) -> bool:
    """A long segment with very little text usually means Whisper skipped or
    summarised speech."""
    d = seg.end - seg.start
    return d > 8 and len(seg.text) / d < 4


def _speech_regions(audio: np.ndarray, min_silence_ms: int = 500, max_s: float = float("inf")) -> list[tuple[int, int]]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    regions = get_speech_timestamps(
        audio,
        VadOptions(min_silence_duration_ms=min_silence_ms, speech_pad_ms=200, max_speech_duration_s=max_s),
    )
    return [(r["start"], r["end"]) for r in regions]


def utterances(audio: np.ndarray, pack_short: bool) -> list[tuple[int, int]]:
    """Split speech at pauses >= 0.4 s (speaker turns nearly always have one).
    With pack_short, fragments under 2 s are attached to a neighbour to save
    per-utterance overhead (needed on CPU, not on GPU)."""
    out: list[list[int]] = []
    for a, b in _speech_regions(audio, min_silence_ms=400, max_s=MAX_UTTERANCE_S):
        if (
            pack_short and out
            and (out[-1][1] - out[-1][0]) / SR < 2.0
            and (a - out[-1][1]) / SR < 1.0
            and (b - out[-1][0]) / SR <= MAX_UTTERANCE_S
        ):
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
    def __init__(self, engine, audio: np.ndarray, speaker: str, langs: list[str]):
        self.engine, self.audio, self.speaker = engine, audio, speaker
        self.prev_lang = langs[0]
        self.prev_text = ""

    def span(self, a: int, b: int, depth: int = 0) -> list[Segment]:
        """Decode audio[a:b] on its own; recurse into any speech it skipped."""
        piece = self.audio[a:b]
        raw, lang = self.engine.decode(piece, self.prev_lang)
        self.prev_lang = lang
        offset = a / SR
        segs: list[Segment] = []
        for s in raw:
            text = _clean(s["text"])
            if _is_junk(text, self.prev_text, s):
                continue
            self.prev_text = text
            segs.append(Segment(round(offset + s["start"], 2), round(offset + s["end"], 2), self.speaker, lang, text))
        good = [s for s in segs if not _suspicious(s)]
        if depth < 3 and good:
            for ha, hb in _uncovered(_speech_regions(piece), good, offset):
                if (ha, hb) != (0, len(piece)):
                    good += self.span(a + ha, a + hb, depth + 1)
        return good or segs

    def run(self, pieces: list[tuple[int, int]], on_progress: Callable[[int], None]) -> list[Segment]:
        out: list[Segment] = []
        for a, b in pieces:
            out += self.span(a, b)
            on_progress(b - a)
        return out


def _ts(t: float, srt: bool = False) -> str:
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    if srt:
        return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int((s % 1) * 1000):03d}"
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d}"


def _mmss(t: float) -> str:
    t = int(t)
    return f"{t // 60}:{t % 60:02d}"


def write_outputs(
    segments: list[Segment], out_dir: Path, duration: float, notes: Sequence[Note] = ()
) -> Path:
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
    md = [
        f"# Meeting transcript — {out_dir.name}",
        "",
        f"Duration: {_ts(duration)} · Languages: {', '.join(langs) or '—'} · "
        "Speakers: You = my microphone, Them = everyone else on the call",
        "",
    ]
    pending = sorted(notes, key=lambda n: n.t)
    ni = 0
    for p in paras:
        # A note before this paragraph's start goes first; on a tie it goes after.
        while ni < len(pending) and pending[ni].t < p.start:
            md += [notes_mod.markdown_line(pending[ni]), ""]
            ni += 1
        md.append(f"**[{_ts(p.start)}] {p.speaker}:** {p.text}")
        md.append("")
    for n in pending[ni:]:
        md += [notes_mod.markdown_line(n), ""]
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


def transcribe_dir(
    out_dir: Path,
    model_name: str,
    langs: list[str],
    engine_kind: str = "auto",
    on_status: Callable[[str], None] | None = None,
) -> Path:
    tracks = []
    for fname, speaker in TRACKS:
        path = out_dir / fname
        if path.exists() and path.stat().st_size > 0:
            tracks.append((speaker, load_audio(path)))
        else:
            print(f"  {speaker:<4} (no {fname}, skipped)")

    print(f"Loading {model_name} …")
    engine = open_engine(engine_kind, model_name, langs, out_dir)
    print(f"Engine: {engine.name}")

    t0 = time.monotonic()
    plan = [(spk, audio, utterances(audio, engine.pack_short_utterances)) for spk, audio in tracks]
    total = sum(b - a for _, _, pieces in plan for a, b in pieces) or 1
    done = 0
    segments: list[Segment] = []
    duration = max((len(a) / SR for _, a in tracks), default=0.0)

    def progress(speaker: str):
        def cb(n: int) -> None:
            nonlocal done
            done += n
            el = max(time.monotonic() - t0, 1e-6)
            rate = (done / SR) / el
            eta = (total - done) / SR / rate if rate > 0 else 0
            line = f"{speaker:<4} {100 * done / total:5.1f}%  {rate:4.1f}× realtime  ~{_mmss(eta)} left"
            sys.stdout.write(f"\r  {line}\033[K")
            sys.stdout.flush()
            if on_status:
                on_status(f"transcribing {line}")
        return cb

    try:
        for speaker, audio, pieces in plan:
            segments += _Track(engine, audio, speaker, langs).run(pieces, progress(speaker))
    finally:
        engine.close()
    sys.stdout.write("\n")

    md_path = write_outputs(segments, out_dir, duration, notes_mod.load(out_dir))
    print(f"Transcribed {_ts(duration)} of audio in {_ts(time.monotonic() - t0)} on {engine.name}")
    return md_path
