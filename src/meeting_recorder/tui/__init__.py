"""The Textual terminal UI. Textual is imported only inside this package."""

from __future__ import annotations

import asyncio
import atexit
import os
import signal
from pathlib import Path
from typing import Callable, Literal

_EXIT_SIGNALS = (signal.SIGHUP, signal.SIGTERM)


def run(screen: Literal["meeting", "library"], out_dir: Path | None = None, *, root: Path,
        kill: Callable[[int, int], None] = os.kill) -> int:
    from .app import MeetApp

    app = MeetApp(screen, out_dir, root, kill)

    def on_exit_signal(signum, frame) -> None:
        # Closed terminal (SIGHUP) or `kill` (SIGTERM): ffplay runs in its own
        # session, so stop it ourselves, then leave the app the normal way.
        app.player.stop()
        try:
            asyncio.get_running_loop().call_soon_threadsafe(app.exit)
        except RuntimeError:
            app.exit()

    prev = {sig: signal.signal(sig, on_exit_signal) for sig in _EXIT_SIGNALS}
    atexit.register(app.player.stop)
    try:
        app.run()
    finally:
        app.player.stop()
        for sig, handler in prev.items():
            signal.signal(sig, handler)
        atexit.unregister(app.player.stop)
    return app.return_code or 0
