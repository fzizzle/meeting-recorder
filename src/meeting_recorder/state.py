"""Shared state of the running `meet` process, so `meet status` / `meet stop`
work from any terminal. One JSON file in $XDG_RUNTIME_DIR."""

from __future__ import annotations

import json
import os
from pathlib import Path

STATE_FILE = Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".cache")) / "meet-recorder.json"


def write(**fields) -> None:
    data = read() or {}
    data.update(fields, pid=os.getpid())
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(STATE_FILE)


def read() -> dict | None:
    try:
        data = json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return None
    pid = data.get("pid")
    if not pid or not _alive(pid):
        return None
    return data


def clear() -> None:
    data = None
    try:
        data = json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        pass
    if data and data.get("pid") == os.getpid():
        STATE_FILE.unlink(missing_ok=True)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
