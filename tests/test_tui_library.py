import asyncio
import subprocess
import sys
import time
from pathlib import Path

import pytest

from meeting_recorder import state

TEAMS = "2026-11-05_1800_teams-call"


def _live(root):
    state.write(root / "2026-11-06_1200_live", phase="recording", started_at=time.time() - 10,
                elapsed="0:00:10", you_db=-30, them_db=-90, warning="")


def _app(root):
    from meeting_recorder.tui.app import MeetApp

    return MeetApp("library", None, root, lambda pid, sig: None)


def _run(app, body):
    async def go():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await body(pilot)
    asyncio.run(go())


def _table(app):
    from textual.widgets import DataTable

    return app.screen.query_one(DataTable)


def _rows(app):
    t = _table(app)
    return [[str(c) for c in t.get_row_at(i)] for i in range(t.row_count)]


async def _goto(pilot, app, name):
    rows = _rows(app)
    idx = next(i for i, r in enumerate(rows) if name in " ".join(r))
    _table(app).move_cursor(row=idx)
    await pilot.pause()


def test_library_lists_rows(meetings_root):
    _live(meetings_root)
    app = _app(meetings_root)

    async def body(pilot):
        from meeting_recorder.tui.library import LibraryScreen

        assert isinstance(app.screen, LibraryScreen)
        t = _table(app)
        assert [str(c.label) for c in t.columns.values()] == ["Date", "Name", "Length", "Status"]
        rows = _rows(app)
        assert len(rows) == 4
        assert rows[0][3] == "● REC"
        assert rows[1] == ["05 Nov 18:00", "teams-call", "00:20:48", "✓ summary"]
        assert [r[3] for r in rows[2:]] == ["transcript only", "audio only"]

    _run(app, body)


def test_header_gpu_and_cpu(meetings_root, tmp_path, monkeypatch):
    from meeting_recorder import engines

    gpu = tmp_path / "whisper.cpp"
    (gpu / "build/bin").mkdir(parents=True)
    (gpu / "build/bin/whisper-server").write_bytes(b"")
    monkeypatch.setattr(engines, "WHISPER_CPP_DIR", gpu)
    app = _app(meetings_root)

    async def body(pilot):
        from textual.widgets import Static

        head = app.screen.query_one("#banner", Static)
        assert "idle · GPU ready" in str(head.render())
        monkeypatch.setattr(engines, "WHISPER_CPP_DIR", tmp_path / "missing")
        app.screen.refresh_rows()
        await pilot.pause()
        assert "idle · CPU only" in str(head.render())

    _run(app, body)


def test_enter_opens_meeting(meetings_root):
    app = _app(meetings_root)

    async def body(pilot):
        from meeting_recorder.tui.meeting import MeetingScreen

        await _goto(pilot, app, "teams-call")
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, MeetingScreen)
        assert app.screen.out_dir.name == TEAMS
        await pilot.press("L")  # back to the same library, not a new one
        await pilot.pause()
        from meeting_recorder.tui.library import LibraryScreen

        assert isinstance(app.screen, LibraryScreen)
        assert sum(isinstance(s, LibraryScreen) for s in app.screen_stack) == 1

    _run(app, body)


def test_search_and_open_at_line(meetings_root):
    (meetings_root / TEAMS / "transcript.md").write_text(
        "# Meeting\n\nDuration: 00:20:48 · Languages: en,fr\n\n"
        "**[00:00:05] You:** bonjour\n\n**[00:06:04] Them:** on va vérifier [le] budget\n\n"
        "**[00:07:00] You:** ok\n", encoding="utf-8")
    app = _app(meetings_root)

    async def body(pilot):
        from textual.widgets import OptionList
        from meeting_recorder.tui.meeting import MeetingScreen

        await pilot.press("slash")
        await pilot.pause()
        for ch in "vérifier":
            await pilot.press(ch)
        await pilot.press("enter")
        await pilot.pause()
        rows = _rows(app)
        assert len(rows) == 1
        assert "[00:06:04]" in rows[0][0]
        assert rows[0][0].startswith(f"{TEAMS} · ")
        assert "[le] budget" in rows[0][0]  # plain text, not markup
        await pilot.press("enter")
        await pilot.pause(0.6)
        assert isinstance(app.screen, MeetingScreen)
        assert app.screen.focus_ts == 364.0
        assert app.screen.query_one("#tabs").active == "tab-transcript"
        assert app.screen.query_one("#transcript", OptionList).highlighted == 1

    _run(app, body)


def test_search_query_is_not_markup(meetings_root):
    app = _app(meetings_root)

    async def body(pilot):
        await pilot.press("slash")
        for ch in "[/x]":
            await pilot.press(ch)
        await pilot.press("enter")
        await pilot.pause()
        labels = [str(c.label) for c in _table(app).columns.values()]
        assert labels == ["Results for “[/x]”"]
        assert app.screen.hits == []

    _run(app, body)


def test_meeting_t_transcribes_audio_only(meetings_root, monkeypatch):
    from meeting_recorder.tui import spawn

    calls = []
    monkeypatch.setattr(spawn, "spawn_transcribe", calls.append)
    folder = meetings_root / "2026-11-03_1000"
    app = _app(meetings_root)

    async def body(pilot):
        from textual.widgets import Static
        from meeting_recorder.tui.meeting import MeetingScreen

        rows = _rows(app)
        _table(app).move_cursor(row=next(i for i, r in enumerate(rows) if r[0] == "03 Nov 10:00"))
        await pilot.press("enter")
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, MeetingScreen) and screen.out_dir == folder
        assert "press t to transcribe" in str(screen.query_one("#header", Static).render())
        await pilot.press("t")
        await pilot.pause()
        await pilot.press("t")  # a second press does not spawn twice
        await pilot.pause()
        assert calls == [folder]
        state.write(folder, phase="transcribing", progress="transcribing 40%")
        screen.poll()
        await pilot.pause()
        assert "transcribing 40%" in str(screen.query_one("#header", Static).render())
        state.clear(folder)
        (folder / "transcript.md").write_text("**[00:00:01] You:** hi\n", encoding="utf-8")
        screen.poll()
        await pilot.pause()
        assert screen.done
        assert screen.query_one("#tabs").active == "tab-summary"

    _run(app, body)


def test_meeting_t_spawn_argv(meetings_root, monkeypatch):
    from meeting_recorder.tui.meeting import MeetingScreen

    calls = []

    class FakePopen:
        def __init__(self, argv, **kw):
            calls.append((argv, kw))

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    folder = meetings_root / "2026-11-03_1000"
    from meeting_recorder.tui.app import MeetApp

    app = MeetApp("meeting", folder, meetings_root, lambda pid, sig: None)

    async def body(pilot):
        assert isinstance(app.screen, MeetingScreen)
        await pilot.press("t")
        await pilot.pause()

    _run(app, body)
    assert [c[0] for c in calls] == [[sys.executable, "-m", "meeting_recorder", "transcribe",
                                      str(folder)]]
    assert calls[0][1]["start_new_session"] is True


def test_search_escape_returns_to_list(meetings_root):
    app = _app(meetings_root)

    async def body(pilot):
        await pilot.press("slash")
        for ch in "hello":
            await pilot.press(ch)
        await pilot.press("enter")
        await pilot.pause()
        assert len(_rows(app)) == 1
        await pilot.press("escape")
        await pilot.pause()
        assert len(_rows(app)) == 4
        assert [str(c.label) for c in _table(app).columns.values()][0] == "Date"

    _run(app, body)


def test_t_transcribes_audio_only_detached(meetings_root, monkeypatch):
    from meeting_recorder.tui import library as tl

    calls = []

    class FakePopen:
        def __init__(self, argv, **kw):
            calls.append((argv, kw))

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    app = _app(meetings_root)
    folder = meetings_root / "2026-11-03_1000"

    async def body(pilot):
        await _goto(pilot, app, "teams-call")
        await pilot.press("t")  # has a transcript: nothing happens
        await pilot.pause()
        assert calls == []
        rows = _rows(app)
        _table(app).move_cursor(row=next(i for i, r in enumerate(rows) if r[0] == "03 Nov 10:00"))
        await pilot.pause()
        assert _rows(app)[_table(app).cursor_row][3] == "audio only"
        await pilot.pause()
        await pilot.press("t")
        await pilot.pause()
        await pilot.press("t")  # a second press does not spawn twice
        await pilot.pause()
        state.write(folder, phase="queued", progress="queued (waiting for x)")
        app.screen.refresh_rows()
        await pilot.pause()
        assert "queued" in [r[3] for r in _rows(app)]

    _run(app, body)
    assert len(calls) == 1
    argv, kw = calls[0]
    assert argv == [sys.executable, "-m", "meeting_recorder", "transcribe", str(folder)]
    assert kw["start_new_session"] is True
    assert kw["stdin"] is subprocess.DEVNULL
    assert kw["stdout"].name == str(folder / ".transcribe.log")


def test_q_on_library_confirms_while_recording(meetings_root):
    _live(meetings_root)
    app = _app(meetings_root)

    async def body(pilot):
        from meeting_recorder.tui.meeting import ConfirmQuit

        await pilot.press("q")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmQuit)
        await pilot.press("n")
        await pilot.pause()
        assert not isinstance(app.screen, ConfirmQuit)

    _run(app, body)


def test_open_command_missing_folder(monkeypatch, capsys):
    from meeting_recorder import main

    monkeypatch.setattr(sys, "argv", ["meet", "open", "/nonexistent"])
    with pytest.raises(SystemExit) as e:
        main()
    assert e.value.code == 1
    assert "Not a folder: /nonexistent" in capsys.readouterr().err


def test_library_and_open_commands_call_tui(meetings_root, tmp_path, monkeypatch):
    from meeting_recorder import config, main, tui

    calls = []
    monkeypatch.setattr(tui, "run", lambda screen, out_dir=None, *, root: calls.append(
        (screen, out_dir, root)) or 0)
    cfg = {**config.load(), "dir": str(meetings_root)}
    monkeypatch.setattr(config, "load", lambda: cfg)
    elsewhere = tmp_path / "elsewhere" / "call"  # `L` from here still lists the configured dir
    elsewhere.mkdir(parents=True)
    for argv in (["meet", "library"], ["meet", "open", str(elsewhere)]):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as e:
            main()
        assert e.value.code == 0
    assert calls == [("library", None, meetings_root),
                     ("meeting", elsewhere.resolve(), meetings_root)]


def test_run_library_headless(meetings_root, monkeypatch):
    from meeting_recorder import tui
    from meeting_recorder.tui.app import MeetApp

    seen = []

    def fake_run(self):
        async def go():
            async with self.run_test() as pilot:
                await pilot.pause()
                seen.append(type(self.screen).__name__)
                seen.append(len(_rows(self)))
        asyncio.run(go())

    monkeypatch.setattr(MeetApp, "run", fake_run)
    assert tui.run("library", root=meetings_root) == 0
    assert seen == ["LibraryScreen", 4]
