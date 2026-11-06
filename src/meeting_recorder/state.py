"""Per-meeting state of running `meet` processes, so `meet status` / `meet stop`
and the TUI work from any terminal. One JSON file per meeting folder."""

from __future__ import annotations

import json
import os
from pathlib import Path

STATE_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".cache")) / "meet"


def _file(out_dir: Path) -> Path:
    return STATE_DIR / f"{out_dir.name}.json"


def _load(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def dir_key(p: Path | str) -> str:
    """A folder as one comparable string: resolved, so symlinks and relative paths match."""
    try:
        return str(Path(p).resolve())
    except OSError:
        return str(p)


def write(out_dir: Path, **fields) -> None:
    path = _file(out_dir)
    data = _load(path) or {}
    data.update(fields, pid=os.getpid(), dir=dir_key(out_dir))
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def read_all() -> list[dict]:
    """Every state whose process is alive, sorted by dir. Stale files are removed."""
    states = []
    try:
        paths = sorted(STATE_DIR.glob("*.json"))
    except OSError:
        return []
    for path in paths:
        data = _load(path)
        pid = data.get("pid") if data else None
        if not isinstance(pid, int) or not pid or not _alive(pid):
            path.unlink(missing_ok=True)
            continue
        states.append(data)
    return sorted(states, key=lambda d: d.get("dir", ""))


def recording() -> dict | None:
    return next((s for s in read_all() if s.get("phase") == "recording"), None)


def for_dir(out_dir: Path) -> dict | None:
    key = dir_key(out_dir)
    return next((s for s in read_all() if s.get("dir") and dir_key(s["dir"]) == key), None)


def clear(out_dir: Path) -> None:
    data = _load(_file(out_dir))
    if data and data.get("pid") == os.getpid():
        _file(out_dir).unlink(missing_ok=True)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
