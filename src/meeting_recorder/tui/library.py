"""The library screen: every meeting folder, transcript search, and transcribe-later."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Input, Static

from .. import engines, library, state
from .logo import RED, banner
from .meeting import ConfirmQuit, MeetingScreen

COLUMNS = ("Date", "Name", "Length", "Status")
REFRESH = 2.0
PENDING = 30.0  # show "starting…" this long after `t`, until the state file appears


def gpu_ready() -> bool:
    return (engines.WHISPER_CPP_DIR / "build/bin/whisper-server").exists()


def spawn_transcribe(out_dir: Path) -> None:
    """Run `meet transcribe <out_dir>` in its own session, logging to the folder."""
    env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
    with open(out_dir / ".transcribe.log", "w") as log:
        subprocess.Popen(
            [sys.executable, "-m", "meeting_recorder", "transcribe", str(out_dir)],
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True, env=env,
        )


class LibraryScreen(Screen):
    AUTO_FOCUS = "#table"
    DEFAULT_CSS = """
    LibraryScreen #banner { height: 5; margin: 0 0 1 0; }
    LibraryScreen #search { display: none; }
    LibraryScreen DataTable { height: 1fr; }
    """
    BINDINGS = [
        Binding("slash", "search", "search"),
        Binding("t", "transcribe", "transcribe"),
        Binding("escape", "escape", "back"),
        Binding("q", "request_quit", "quit"),
    ]

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root
        self.hits: list[library.Hit] | None = None  # None: the meeting list is shown
        self._paths: list[Path] = []
        self._shown: list[tuple] = []
        self._started: dict[Path, float] = {}

    def compose(self) -> ComposeResult:
        yield Static(id="banner")
        yield Input(placeholder="search transcripts", id="search")
        yield DataTable(id="table", cursor_type="row", zebra_stripes=True)
        yield Footer()

    def on_mount(self) -> None:
        self._columns(COLUMNS)
        self.set_interval(REFRESH, self.refresh_rows)
        self.refresh_rows()

    def _columns(self, labels: tuple[str, ...]) -> DataTable:
        table = self.query_one(DataTable)
        table.clear(columns=True)
        for label in labels:
            table.add_column(label)
        self._shown = []
        return table

    # the meeting list

    def _status(self, m: library.Meeting) -> Text:
        if m.status == "audio only" and time.monotonic() - self._started.get(m.path, -PENDING) < PENDING:
            return Text("starting…")
        return Text(m.status, style=f"bold {RED}" if m.status == "● REC" else "")

    def refresh_rows(self) -> None:
        live = state.read_all()
        rec = next((s for s in live if s.get("phase") == "recording"), None)
        engine = "GPU ready" if gpu_ready() else "CPU only"
        if rec:
            line = f"● REC {rec.get('elapsed', '')} {Path(rec.get('dir', '')).name} · {engine}"
        else:
            line = f"idle · {engine}"
        self.query_one("#banner", Static).update(banner(bool(rec), "library", line))
        if self.hits is not None:
            return
        meetings = library.scan(self.root, live)
        rows = [(m.path, m.when.strftime("%d %b %H:%M") if m.when else "",
                 m.name or ("" if m.when else m.path.name), m.duration, self._status(m))
                for m in meetings]
        if rows == self._shown:
            return
        table = self.query_one(DataTable)
        keep = self._paths[table.cursor_row] if 0 <= table.cursor_row < len(self._paths) else None
        table.clear()
        for path, *cells in rows:
            table.add_row(*(c if isinstance(c, Text) else Text(c) for c in cells), key=str(path))
        self._paths = [r[0] for r in rows]
        self._shown = rows
        if keep in self._paths:
            table.move_cursor(row=self._paths.index(keep))

    def _current(self) -> int | None:
        table = self.query_one(DataTable)
        return table.cursor_row if table.row_count else None

    # keys

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        idx = event.cursor_row
        if self.hits is not None:
            if 0 <= idx < len(self.hits):
                hit = self.hits[idx]
                self.app.push_screen(MeetingScreen(hit.path, self.app.kill,
                                                   focus_ts=library.parse_ts(f"[{hit.ts}]")))
        elif 0 <= idx < len(self._paths):
            self.app.push_screen(MeetingScreen(self._paths[idx], self.app.kill))

    def action_transcribe(self) -> None:
        idx = self._current()
        if self.hits is not None or idx is None or idx >= len(self._shown):
            return
        path, status = self._shown[idx][0], self._shown[idx][-1].plain
        if status == "starting…":
            self.notify("transcription already started")
            return
        if status != "audio only":
            self.notify(f"{path.name}: {status}", markup=False)
            return
        try:
            spawn_transcribe(path)
        except OSError as e:
            self.notify(f"could not start transcription: {e}", severity="error", markup=False)
            return
        self._started[path] = time.monotonic()
        self.notify(f"transcribing {path.name} (log: .transcribe.log)", markup=False)
        self.refresh_rows()

    def action_search(self) -> None:
        inp = self.query_one("#search", Input)
        inp.display = True
        inp.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        query = event.value.strip()
        event.input.display = False
        table = self.query_one(DataTable)
        if not query:
            self._show_list()
            return
        self.hits = library.search(self.root, query)
        self._columns((f"Results for “{query}”",))
        for hit in self.hits:
            line = hit.line.replace("**", "")
            table.add_row(Text(f"{hit.path.name} · {line}"))
        if not self.hits:
            self.notify("no matches", markup=False)
        table.focus()

    def _show_list(self) -> None:
        self.hits = None
        self._columns(COLUMNS)
        self.refresh_rows()
        self.query_one(DataTable).focus()

    def action_escape(self) -> None:
        inp = self.query_one("#search", Input)
        if inp.display:
            inp.value = ""
            inp.display = False
            if self.hits is None:
                self.query_one(DataTable).focus()
                return
        if self.hits is not None:
            self._show_list()
        elif len(self.app.screen_stack) > 2:
            self.app.pop_screen()

    def action_request_quit(self) -> None:
        if state.recording() is None:
            self.app.exit()
            return
        self.app.push_screen(ConfirmQuit(), lambda yes: self.app.exit() if yes else None)
