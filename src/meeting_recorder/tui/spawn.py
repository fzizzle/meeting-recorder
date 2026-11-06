"""Start a detached `meet transcribe` for a folder; shared by the library and meeting screens."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PENDING = 30.0  # show "starting…" this long after `t`, until the state file appears


def has_audio(out_dir: Path) -> bool:
    return any((out_dir / f).exists() for f in ("you.flac", "them.flac"))


def spawn_transcribe(out_dir: Path) -> None:
    """Run `meet transcribe <out_dir>` in its own session, logging to the folder."""
    env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
    with open(out_dir / ".transcribe.log", "w") as log:
        subprocess.Popen(
            [sys.executable, "-m", "meeting_recorder", "transcribe", str(out_dir)],
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True, env=env,
        )
