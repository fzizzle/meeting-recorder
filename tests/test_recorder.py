"""Stopping a recording, without ffmpeg: a fake process that takes a while to finalise."""

import os
import signal
from pathlib import Path

import pytest

from meeting_recorder import state
from meeting_recorder.recorder import Recorder


class SlowFfmpeg:
    """Finalises on SIGINT; while it does, the user presses Ctrl+C again."""

    def __init__(self, seen):
        self.seen, self.done = seen, False

    def poll(self):
        return 0 if self.done else None

    def send_signal(self, sig):
        self.seen.append(("signal", sig))

    def wait(self, timeout=None):
        st = state.for_dir(self.out_dir) or {}
        self.seen.append(("phase while finalising", st.get("phase")))
        os.kill(os.getpid(), signal.SIGINT)  # a second Ctrl+C / meet stop
        self.done = True
        return 0

    def kill(self):
        pass


@pytest.fixture
def restore_sigint():
    prev = signal.getsignal(signal.SIGINT)
    yield
    signal.signal(signal.SIGINT, prev)


def test_stop_marks_stopping_and_survives_a_second_sigint(tmp_path, restore_sigint):
    out = tmp_path / "2026-11-05_1800_x"
    out.mkdir()
    rec = Recorder("mic", "mon", out)
    seen = []
    rec.proc = SlowFfmpeg(seen)
    rec.proc.out_dir = out
    state.write(out, phase="recording", started_at=1.0)
    hits = []
    signal.signal(signal.SIGINT, lambda *_: hits.append(1))  # what run() installs
    rec._finalise(prev=signal.default_int_handler)
    assert seen == [("signal", signal.SIGINT), ("phase while finalising", "stopping")]
    assert hits == [1]  # the second SIGINT only set the flag, no KeyboardInterrupt
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    st = state.for_dir(out)
    assert st["phase"] == "stopping" and st["started_at"] == 1.0
    assert state.recording() is None
