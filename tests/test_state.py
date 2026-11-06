import json
import os
import subprocess
from pathlib import Path

from meeting_recorder import _recording_blocker, state


def test_write_and_read_roundtrip():
    d = Path("/m/2026-11-05_1800_x")
    state.write(d, phase="recording", started_at=1.0)
    [st] = state.read_all()
    assert st["phase"] == "recording"
    assert st["dir"] == "/m/2026-11-05_1800_x"
    assert st["pid"] == os.getpid()


def test_two_meetings_are_separate():
    a, b = Path("/m/a"), Path("/m/b")
    state.write(a, phase="recording")
    state.write(b, phase="transcribing")
    assert len(state.read_all()) == 2
    assert state.recording()["dir"] == str(a)


def test_dead_pid_files_are_ignored_and_removed():
    p = subprocess.Popen(["true"])
    p.wait()
    state.STATE_DIR.mkdir(parents=True)
    f = state.STATE_DIR / "c.json"
    f.write_text(json.dumps({"pid": p.pid, "dir": "/m/c", "phase": "recording"}))
    assert state.read_all() == []
    assert not f.exists()


def test_clear_only_own_pid():
    state.STATE_DIR.mkdir(parents=True)
    f = state.STATE_DIR / "d.json"
    f.write_text(json.dumps({"pid": os.getppid(), "dir": "/m/d", "phase": "recording"}))
    state.clear(Path("/m/d"))
    assert f.exists()
    state.write(Path("/m/e"), phase="recording")
    state.clear(Path("/m/e"))
    assert state.for_dir(Path("/m/e")) is None


def test_record_allowed_while_other_meeting_processing():
    state.write(Path("/m/b"), phase="transcribing")
    assert _recording_blocker() is None
    state.write(Path("/m/b"), phase="recording")
    assert _recording_blocker()["dir"] == "/m/b"


def test_for_dir_matches_through_a_symlinked_meetings_dir(tmp_path):
    real = tmp_path / "real"
    (real / "2026-11-05_1800_x").mkdir(parents=True)
    link = tmp_path / "Meetings"
    link.symlink_to(real)
    state.write(link / "2026-11-05_1800_x", phase="recording")
    assert state.for_dir(real / "2026-11-05_1800_x")["phase"] == "recording"
    assert state.for_dir(link / "2026-11-05_1800_x")["phase"] == "recording"
    assert state.read_all()[0]["dir"] == str((real / "2026-11-05_1800_x").resolve())


def test_for_dir_matches_a_relative_dir(tmp_path, monkeypatch):
    (tmp_path / "m").mkdir()
    monkeypatch.chdir(tmp_path)
    state.write(Path("m"), phase="transcribing")
    assert state.for_dir(tmp_path / "m")["phase"] == "transcribing"


def test_stopping_meeting_is_not_recording():
    state.write(Path("/m/a"), phase="stopping", progress="stopping…")
    assert state.recording() is None
    assert _recording_blocker() is None
