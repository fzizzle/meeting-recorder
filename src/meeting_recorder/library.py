"""Scan the meetings folder, search transcripts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import summary

TS_RE = re.compile(r"\[(\d{2}):(\d{2}):(\d{2})\]")
_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{4})(?:_(.*))?$")
_DUR_RE = re.compile(r"^Duration:\s*(\d{2}:\d{2}:\d{2})", re.M)
_LABEL_RE = re.compile(r"^\*\*\[[^\]]*\].*?:\*\*\s*")
_LIVE = {"recording": "● REC", "queued": "queued", "transcribing": "transcribing",
         "summarizing": "summarizing"}
_MARKERS = ("you.flac", "them.flac", "transcript.md")


def parse_ts(text: str) -> float | None:
    m = TS_RE.search(text)
    if not m:
        return None
    h, mi, s = (int(g) for g in m.groups())
    return float(h * 3600 + mi * 60 + s)


@dataclass
class Meeting:
    path: Path
    when: datetime | None
    name: str
    duration: str
    status: str


@dataclass
class Hit:
    path: Path
    ts: str
    line: str


def parse_name(name: str) -> tuple[datetime | None, str]:
    m = _NAME_RE.match(name)
    if not m:
        return None, ""
    try:
        when = datetime.strptime(m[1] + m[2], "%Y-%m-%d%H%M")
    except ValueError:
        return None, ""
    return when, m[3] or ""


def duration_of(d: Path) -> str:
    try:
        m = _DUR_RE.search((d / "transcript.md").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return "?"
    return m[1] if m else "?"


def _key(p: Path) -> str:
    try:
        return str(p.resolve())
    except OSError:
        return str(p)


def scan(root: Path, live: list[dict]) -> list[Meeting]:
    phases = {_key(Path(s["dir"])): s.get("phase") for s in live if s.get("dir")}
    found: list[tuple[datetime, Meeting]] = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    for d in entries:
        try:
            if not d.is_dir() or not any((d / f).exists() for f in _MARKERS):
                continue
            when, name = parse_name(d.name)
            sort_when = when or datetime.fromtimestamp(d.stat().st_mtime)
        except OSError:
            continue
        phase = _LIVE.get(phases.get(_key(d)) or "")
        if phase:
            status = phase
        elif summary.displayed_summary(d):
            status = "✓ summary"
        elif (d / "transcript.md").exists():
            status = "transcript only"
        else:
            status = "audio only"
        found.append((sort_when, Meeting(d, when, name, duration_of(d), status)))
    found.sort(key=lambda t: t[0], reverse=True)
    return [m for _, m in found]


def search(root: Path, query: str, limit: int = 200) -> list[Hit]:
    q = query.casefold()
    if not q:
        return []
    hits: list[Hit] = []
    for m in scan(root, []):
        try:
            text = (m.path / "transcript.md").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if not line.startswith("**[") or q not in _LABEL_RE.sub("", line, count=1).casefold():
                continue
            t = TS_RE.search(line)
            if not t:
                continue
            hits.append(Hit(m.path, ":".join(t.groups()), line))
            if len(hits) >= limit:
                return hits
    return hits
