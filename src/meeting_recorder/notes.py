"""Bookmarks and free-text notes taken during a call, stored as JSON lines."""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

FILENAME = "notes.jsonl"


@dataclass
class Note:
    t: float
    kind: Literal["bookmark", "note"]
    text: str = ""


def add(out_dir: Path, note: Note) -> None:
    line = json.dumps(asdict(note), ensure_ascii=False) + "\n"
    with open(out_dir / FILENAME, "a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def load(out_dir: Path) -> list[Note]:
    path = out_dir / FILENAME
    if not path.exists():
        return []
    notes: list[Note] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
            kind = d["kind"]
            if kind not in ("bookmark", "note"):
                continue
            t = float(d["t"])
            if not math.isfinite(t) or t < 0:
                continue
            notes.append(Note(t, kind, str(d.get("text", ""))))
        except (ValueError, KeyError, TypeError):
            continue
    notes.sort(key=lambda n: n.t)
    return notes


def markdown_line(note: Note) -> str:
    from .transcribe import _ts  # lazy: transcribe imports this module

    if note.kind == "bookmark":
        return f"**[{_ts(note.t)}] ★ Bookmark**"
    text = " ".join(note.text.split())
    return f"**[{_ts(note.t)}] ★ Note:** {text}"
