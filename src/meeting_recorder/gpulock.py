"""Serialises GPU work across `meet` processes with an flock'd file."""

from __future__ import annotations

import fcntl
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from . import state


@contextmanager
def gpu_lock(holder: str, on_wait: Callable[[str], None] | None = None) -> Iterator[None]:
    state.STATE_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(state.STATE_DIR / "gpu.lock", os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            current = os.pread(fd, 4096, 0).decode(errors="replace").strip() or "another job"
            if on_wait:
                on_wait(current)
            fcntl.flock(fd, fcntl.LOCK_EX)
        os.ftruncate(fd, 0)
        os.pwrite(fd, holder.encode(), 0)
        yield
    finally:
        os.close(fd)  # closing releases the flock
