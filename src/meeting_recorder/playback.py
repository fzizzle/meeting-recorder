"""Play meeting audio with ffplay."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

_BASE = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "error"]


def esc(path: Path | str) -> str:
    """Escape twice: for the filter option value, then for the filtergraph."""
    opt = re.sub(r"([\\':])", r"\\\1", str(path))
    return re.sub(r"([\\',;\[\]])", r"\\\1", opt)


def play_cmd(out_dir: Path, t: float) -> list[str] | None:
    s = max(0.0, float(t) - 2)
    tracks = [p for p in (out_dir / "you.flac", out_dir / "them.flac") if p.exists()]
    if len(tracks) == 2:
        you, them = tracks
        graph = (f"amovie={esc(you)}:seek_point={s}[a];amovie={esc(them)}:seek_point={s}[b];"
                 "[a][b]amix=inputs=2:normalize=0")
        return [*_BASE, "-f", "lavfi", graph]
    if tracks:
        return [*_BASE, "-ss", str(s), str(tracks[0])]
    return None


class Player:
    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None

    @property
    def playing(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def play(self, out_dir: Path, t: float) -> bool:
        self.stop()
        cmd = play_cmd(out_dir, t)
        if cmd is None:
            return False
        try:
            self._proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            self._proc = None
            return False
        return True

    def stop(self) -> None:
        p, self._proc = self._proc, None
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
