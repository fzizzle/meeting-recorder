import pytest

from meeting_recorder import state


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "STATE_DIR", tmp_path / "run")


@pytest.fixture(autouse=True)
def _no_notifications(monkeypatch):
    from meeting_recorder import recorder

    monkeypatch.setattr(recorder, "notify", lambda *a, **k: None)
