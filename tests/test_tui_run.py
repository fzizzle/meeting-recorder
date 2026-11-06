"""tui.run stops playback when the terminal closes or the TUI is killed."""

import atexit
import signal

import pytest

from meeting_recorder import tui


class FakePlayer:
    def __init__(self):
        self.stops = 0

    def stop(self):
        self.stops += 1


class FakeApp:
    instances = []

    def __init__(self, *a):
        self.player = FakePlayer()
        self.exited = False
        self.return_code = 0
        self.handlers = {}
        FakeApp.instances.append(self)

    def run(self):
        for sig in (signal.SIGHUP, signal.SIGTERM):
            self.handlers[sig] = signal.getsignal(sig)
        stops = self.player.stops
        self.handlers[signal.SIGHUP](signal.SIGHUP, None)
        self.stops_after_hup = self.player.stops - stops

    def exit(self, *a, **k):
        self.exited = True


@pytest.fixture
def fake_app(monkeypatch):
    import meeting_recorder.tui.app as app_mod

    FakeApp.instances.clear()
    monkeypatch.setattr(app_mod, "MeetApp", FakeApp)
    registered = []
    monkeypatch.setattr(atexit, "register", lambda f, *a, **k: registered.append(f) or f)
    monkeypatch.setattr(atexit, "unregister", lambda f: registered.remove(f))
    return registered


def test_sighup_stops_the_player_and_exits(tmp_path, fake_app):
    before = {s: signal.getsignal(s) for s in (signal.SIGHUP, signal.SIGTERM)}
    assert tui.run("library", root=tmp_path) == 0
    [app] = FakeApp.instances
    assert app.stops_after_hup == 1
    assert app.exited
    for sig in (signal.SIGHUP, signal.SIGTERM):
        assert app.handlers[sig] is not before[sig]
        assert signal.getsignal(sig) is before[sig]  # restored afterwards


def test_atexit_backstop_is_registered_during_run(tmp_path, fake_app, monkeypatch):
    seen = []
    monkeypatch.setattr(FakeApp, "run", lambda self: seen.append(list(fake_app)))
    tui.run("library", root=tmp_path)
    [app] = FakeApp.instances
    assert seen == [[app.player.stop]]
    assert fake_app == []
