"""The Textual terminal UI. Textual is imported only inside this package."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Literal


def run(screen: Literal["meeting", "library"], out_dir: Path | None = None, *, root: Path,
        kill: Callable[[int, int], None] = os.kill) -> int:
    from .app import MeetApp

    app = MeetApp(screen, out_dir, root, kill)
    try:
        app.run()
    finally:
        app.player.stop()
    return app.return_code or 0
