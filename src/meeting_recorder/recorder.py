"""Record mic ("You") and system output ("Them") to separate FLAC files.

One ffmpeg process captures everything so both tracks share a start time.
Besides the files, ffmpeg streams a low-rate 2-channel PCM copy
(L = you, R = them) to stdout, which drives the live level meters.
"""

from __future__ import annotations

import math
import re
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from . import state

METER_RATE = 8000
METER_CHUNK = METER_RATE // 10  # 100 ms of frames
SILENCE_DB = -68.0  # call audio is tapped after the volume knob, so it can be quiet

RED = "\033[31m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
DIM = "\033[2m"
BOLD = "\033[1m"
RESET = "\033[0m"


def notify(summary: str, body: str = "", urgency: str = "normal") -> None:
    if shutil.which("notify-send"):
        subprocess.run(
            ["notify-send", "-a", "Meeting recorder", "-u", urgency, summary, body],
            check=False,
            stderr=subprocess.DEVNULL,
            env={k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"},
        )


def build_ffmpeg_cmd(mic: str, monitor: str, out_dir: Path) -> list[str]:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]
    for src in (mic, monitor):
        cmd += ["-thread_queue_size", "4096", "-f", "pulse", "-i", src]

    graph = (
        "[0:a]aformat=sample_rates=48000:channel_layouts=mono,asplit=2[you][youm];"
        "[1:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[them][themm];"
        "[themm]pan=mono|c0=0.5*c0+0.5*c1[themmono];"
        "[youm][themmono]amerge=inputs=2,"
        f"aresample={METER_RATE}[meter]"
    )
    cmd += ["-filter_complex", graph]
    cmd += ["-map", "[you]", "-c:a", "flac", "-flush_packets", "1", str(out_dir / "you.flac")]
    cmd += ["-map", "[them]", "-c:a", "flac", "-flush_packets", "1", str(out_dir / "them.flac")]
    cmd += ["-map", "[meter]", "-f", "s16le", "-ac", "2", "pipe:1"]
    return cmd


def _db(x: np.ndarray) -> float:
    if x.size == 0:
        return -90.0
    rms = math.sqrt(float(np.mean(np.square(x.astype(np.float32) / 32768.0))))
    return 20 * math.log10(rms) if rms > 1e-5 else -90.0


def _bar(db: float, width: int = 20) -> str:
    frac = min(max((db + 75) / 60, 0.0), 1.0)
    filled = int(round(frac * width))
    color = GREEN if db > SILENCE_DB else DIM
    return f"{color}{'█' * filled}{RESET}{DIM}{'·' * (width - filled)}{RESET}"


def _fmt_elapsed(secs: float) -> str:
    s = int(secs)
    return f"{s // 3600:d}:{s // 60 % 60:02d}:{s % 60:02d}"


class Recorder:
    def __init__(self, mic: str, monitor: str, out_dir: Path):
        self.mic = mic
        self.monitor = monitor
        self.out_dir = out_dir
        self.proc: subprocess.Popen | None = None
        self.levels = [-90.0, -90.0]
        self.last_heard = [0.0, 0.0]  # monotonic time each side was last above silence
        self._stop = threading.Event()

    def _read_meter(self) -> None:
        assert self.proc and self.proc.stdout
        nbytes = METER_CHUNK * 2 * 2
        while not self._stop.is_set():
            buf = self.proc.stdout.read(nbytes)
            if not buf:
                break
            frames = np.frombuffer(buf[: len(buf) // 4 * 4], dtype=np.int16).reshape(-1, 2)
            now = time.monotonic()
            for ch in (0, 1):
                db = _db(frames[:, ch])
                # fast attack, slow release so the bar is readable
                self.levels[ch] = db if db > self.levels[ch] else self.levels[ch] * 0.7 + db * 0.3
                if db > SILENCE_DB:
                    self.last_heard[ch] = now

    def _finalise(self, prev) -> None:
        """Stop ffmpeg and wait while it finalises the files. The state says
        `stopping` meanwhile (so nothing attaches to this meeting or offers `s`),
        and SIGINT stays set-only until ffmpeg is done; then `prev` is restored."""
        assert self.proc
        state.write(self.out_dir, phase="stopping", progress="stopping…")
        try:
            if self.proc.poll() is None:
                self.proc.send_signal(signal.SIGINT)  # ffmpeg finalises files on SIGINT
                try:
                    self.proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()
        finally:
            signal.signal(signal.SIGINT, prev)

    def run(self) -> bool:
        """Record until Ctrl+C. Returns True if the recording ended cleanly."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        cmd = build_ffmpeg_cmd(self.mic, self.monitor, self.out_dir)
        (self.out_dir / "ffmpeg.log").write_text(" ".join(cmd) + "\n")
        log = open(self.out_dir / "ffmpeg.log", "a")
        # Own session: Ctrl+C reaches only us, then we stop ffmpeg gracefully.
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=log, start_new_session=True
        )
        reader = threading.Thread(target=self._read_meter, daemon=True)
        reader.start()

        interrupted = threading.Event()
        prev = signal.signal(signal.SIGINT, lambda *_: interrupted.set())
        signal.signal(signal.SIGTERM, lambda *_: interrupted.set())
        signal.signal(signal.SIGHUP, lambda *_: interrupted.set())

        start = time.monotonic()
        started_at = time.time()
        self.last_heard = [start, start]
        notify("● Recording meeting", f"Saving to {self.out_dir}")
        sys.stdout.write("\033[?25l")  # hide cursor
        failed = False
        try:
            blink = 0
            while not interrupted.is_set():
                if self.proc.poll() is not None:
                    failed = True
                    break
                now = time.monotonic()
                elapsed = now - start
                blink ^= 1
                dot = f"{RED}{BOLD}● REC{RESET}" if blink else f"{RED}  REC{RESET}"
                warn = ""
                for label, ch in (("mic", 0), ("call audio", 1)):
                    quiet = now - self.last_heard[ch]
                    if quiet > 60:
                        warn = f"  {YELLOW}no {label} for {int(quiet // 60)}m{RESET}"
                        break
                state.write(
                    self.out_dir, phase="recording", started_at=started_at, elapsed=_fmt_elapsed(elapsed),
                    you_db=round(self.levels[0], 1), them_db=round(self.levels[1], 1),
                    warning=re.sub(r"\x1b\[[0-9;]*m", "", warn).strip(),
                )
                line = (
                    f"\r{dot} {BOLD}{_fmt_elapsed(elapsed)}{RESET}   "
                    f"You {_bar(self.levels[0])}   Them {_bar(self.levels[1])}"
                    f"{warn}   {DIM}Ctrl+C to stop{RESET}\033[K"
                )
                sys.stdout.write(line)
                sys.stdout.flush()
                time.sleep(0.5)
        finally:
            sys.stdout.write("\033[?25h\n")
            sys.stdout.flush()
            self._stop.set()
            try:
                self._finalise(prev)
            finally:
                log.close()

        elapsed = time.monotonic() - start
        if failed:
            err = (self.out_dir / "ffmpeg.log").read_text().strip().splitlines()[-5:]
            print(f"{RED}Recording stopped unexpectedly after {_fmt_elapsed(elapsed)}:{RESET}")
            for ln in err:
                print(f"  {ln}")
            notify("Recording FAILED", "\n".join(err[-2:]), urgency="critical")
        else:
            print(f"■ Stopped after {_fmt_elapsed(elapsed)}")
            notify("■ Recording stopped", f"Duration {_fmt_elapsed(elapsed)}")
        return not failed
