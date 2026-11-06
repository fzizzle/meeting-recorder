"""The meeting screen: live levels and notes while recording, then Summary | Transcript | Audio."""

from __future__ import annotations

import signal
import time
from pathlib import Path
from typing import Callable

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import Footer, Input, OptionList, Static, TabbedContent, TabPane

from .. import library, notes, state, summary
from ..recorder import SILENCE_DB
from . import spawn
from .logo import RED, banner

YOU, THEM = "#3dd68c", "#5eb1ef"
BAR_WIDTH = 28
STOP_WINDOW = 3.0
TABS = ("summary", "transcript", "audio")


def _hms(t: float) -> str:
    s = int(t)
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def level_bar(label: str, db: float, colour: str) -> Text:
    frac = min(max((db + 75) / 60, 0.0), 1.0)
    filled = int(round(frac * BAR_WIDTH))
    style = colour if db > SILENCE_DB else f"dim {colour}"
    out = Text(f"  {label:<5}")
    out.append("█" * filled, style=style)
    out.append("·" * (BAR_WIDTH - filled), style="dim")
    out.append(f"  {db:.0f} dB")
    return out


def _tilde(p: Path) -> str:
    try:
        return "~/" + str(p.relative_to(Path.home()))
    except ValueError:
        return str(p)


def transcript_lines(out_dir: Path) -> list[str]:
    try:
        text = (out_dir / "transcript.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [ln for ln in text.splitlines() if ln.startswith("**[")]


def summary_lines(out_dir: Path) -> list[str]:
    path = summary.displayed_summary(out_dir)
    if path is None:
        reason = out_dir / "summary.unavailable"
        if reason.exists():
            why = reason.read_text(encoding="utf-8", errors="replace").strip()
            return [f"summary unavailable: {why}; run scripts/build-llama-vulkan.sh"]
        return ["no summary"]
    text = path.read_text(encoding="utf-8", errors="replace")
    return [ln for ln in text.splitlines() if not ln.startswith(summary.MARKER_PREFIX)]


def audio_lines(out_dir: Path, transcript: list[str]) -> list[str]:
    items: list[tuple[float, str]] = []
    for n in notes.load(out_dir):
        label = "★ Bookmark" if n.kind == "bookmark" else f"★ Note: {n.text}"
        items.append((n.t, f"[{_hms(n.t)}] {label}"))
    for ln in transcript:
        t = library.parse_ts(ln)
        if t is None or "] ★ " in ln:  # notes already come from notes.jsonl
            continue
        plain = ln.replace("**", "")
        items.append((t, plain if len(plain) <= 90 else plain[:89] + "…"))
    items.sort(key=lambda it: it[0])
    return [s for _, s in items]


class ConfirmQuit(ModalScreen[bool]):
    DEFAULT_CSS = """
    ConfirmQuit { align: center middle; }
    ConfirmQuit #confirm { width: auto; border: round #e5484d; padding: 1 2; }
    """
    BINDINGS = [Binding("y", "answer(True)", "yes"), Binding("n", "answer(False)", "no"),
                Binding("escape", "answer(False)", "no", show=False)]

    def compose(self) -> ComposeResult:
        yield Static("Quit? Recording continues in the background (meet stop to end it)  [y/n]",
                     id="confirm")

    def action_answer(self, yes: bool) -> None:
        self.dismiss(yes)


class MeetingScreen(Screen):
    AUTO_FOCUS = ""  # keys go to the screen; the hidden note Input must not grab them
    DEFAULT_CSS = """
    MeetingScreen #banner { height: 5; margin: 0 0 1 0; }
    MeetingScreen #warning { color: #f5d90a; }
    MeetingScreen #note-input { display: none; }
    MeetingScreen #tabs { display: none; height: 1fr; }
    MeetingScreen OptionList { height: 1fr; }
    """
    BINDINGS = [
        Binding("b", "bookmark", "bookmark"),
        Binding("n", "note", "note"),
        Binding("s", "stop", "stop & transcribe"),
        Binding("t", "transcribe", "transcribe"),
        Binding("escape", "cancel_note", "cancel", show=False),
        Binding("tab", "next_tab", "switch view", priority=True),
        Binding("p", "play", "play audio"),
        Binding("space", "stop_audio", "stop audio"),
        Binding("y", "copy_line", "copy"),
        Binding("Y", "copy_tab", "copy all"),
        Binding("q", "request_quit", "quit"),
    ]

    def __init__(self, out_dir: Path, kill: Callable[[int, int], None], *,
                 focus_ts: float | None = None) -> None:
        super().__init__()
        self.out_dir, self.kill, self.focus_ts = out_dir, kill, focus_ts
        self.st: dict | None = None
        self.done = False
        self._stop_armed = 0.0
        self._note_t = 0.0
        self._spawned = -spawn.PENDING  # monotonic time of the last `t`
        self._lines: dict[str, list[str]] = {}

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(id="banner")
            yield Static(id="header")
            yield Static(id="levels")
            yield Static(id="warning")
            yield Static(id="notes")
            yield Input(placeholder="note", id="note-input")
            yield Static(id="hint")
            with TabbedContent(id="tabs"):
                for name in TABS:
                    with TabPane(name.capitalize(), id=f"tab-{name}"):
                        yield OptionList(id=name)
        yield Footer()

    def on_mount(self) -> None:
        self._timer = self.set_interval(0.5, self.poll)
        self.poll()

    @property
    def recording(self) -> bool:
        return bool(self.st) and self.st.get("phase") == "recording"

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action in ("bookmark", "note", "stop"):
            return self.recording
        if action == "transcribe":
            return self._can_transcribe()
        if action in ("next_tab", "play", "stop_audio", "copy_line", "copy_tab"):
            return self.done
        return True

    # polling

    def poll(self) -> None:
        if self.done:
            return
        was, was_can = self.st, self._can_transcribe()
        self.st = state.for_dir(self.out_dir)
        if (was or {}).get("phase") != (self.st or {}).get("phase"):
            self.refresh_bindings()
        name = self.out_dir.name
        if self.recording:
            self._show_recording()
        elif self.st:
            progress = self.st.get("progress") or self.st.get("phase", "")
            self._set_live(False)
            self.query_one("#banner", Static).update(banner(False, name, progress))
            self.query_one("#header", Static).update(Text(f"{name}  {progress}"))
        elif (self.out_dir / "transcript.md").exists():
            self._show_done()
        elif self._pending():
            self._set_live(False)
            self.query_one("#banner", Static).update(banner(False, name, "starting…"))
            self.query_one("#header", Static).update(Text(f"{name}  starting transcription…"))
        elif spawn.has_audio(self.out_dir):
            self._set_live(False)
            self.query_one("#banner", Static).update(banner(False, name, "no transcript"))
            self.query_one("#header", Static).update(
                Text(f"{name}  no transcript yet — press t to transcribe"))
        else:
            self._set_live(False)
            self.query_one("#banner", Static).update(banner(False, name, "no transcript"))
            self.query_one("#header", Static).update(Text(f"{name}  no audio, no transcript"))
        if self._can_transcribe() != was_can:
            self.refresh_bindings()

    def _set_live(self, live: bool) -> None:
        for wid in ("#levels", "#warning", "#notes"):
            self.query_one(wid).display = live

    def _show_recording(self) -> None:
        st = self.st or {}
        name = self.out_dir.name
        self._set_live(True)
        self.query_one("#banner", Static).update(banner(True, name, "recording"))
        head = Text("● REC ", style=f"bold {RED}")
        head.append(f"{st.get('elapsed', '')}  {name}   ")
        head.append(_tilde(self.out_dir), style="dim")
        self.query_one("#header", Static).update(head)
        levels = level_bar("You", float(st.get("you_db", -90)), YOU)
        levels.append("\n").append_text(level_bar("Them", float(st.get("them_db", -90)), THEM))
        self.query_one("#levels", Static).update(levels)
        self.query_one("#warning", Static).update(Text(str(st.get("warning") or "")))
        rows = [f"  ★ {_hms(n.t)}  {n.text}" if n.kind == "note" else f"  ★ {_hms(n.t)}  bookmark"
                for n in notes.load(self.out_dir)]
        self.query_one("#notes", Static).update(Text("\n".join(["  Bookmarks", *rows]) if rows else ""))
        if self._stop_armed and time.monotonic() - self._stop_armed > STOP_WINDOW:
            self._stop_armed = 0.0
            self.query_one("#hint", Static).update("")

    def _show_done(self) -> None:
        self.done = True
        self._timer.stop()
        self._set_live(False)
        self.query_one("#note-input").display = False
        self.query_one("#hint", Static).update("")
        when, title = library.parse_name(self.out_dir.name)
        parts = [title or self.out_dir.name]
        if when:
            parts.append(f"{when.day} {when:%b %H:%M}")
        dur = library.duration_of(self.out_dir)
        if dur != "?":
            parts.append(dur)
        self.query_one("#banner", Static).update(banner(False, parts[0], "done"))
        self.query_one("#header", Static).update(Text(" · ".join(parts)))
        transcript = transcript_lines(self.out_dir)
        self._lines = {"summary": summary_lines(self.out_dir), "transcript": transcript,
                       "audio": audio_lines(self.out_dir, transcript)}
        for name, lines in self._lines.items():
            ol = self.query_one(f"#{name}", OptionList)
            ol.clear_options()
            ol.add_options([Text(ln or " ") for ln in lines])  # plain text, never markup
        tabs = self.query_one("#tabs", TabbedContent)
        tabs.display = True
        if self.focus_ts is None:
            self._switch("summary")
        else:
            self._jump(self.focus_ts)
        self.refresh_bindings()

    # recording keys

    def _offset(self) -> float:
        started = (self.st or {}).get("started_at")
        return max(0.0, time.time() - float(started)) if started else 0.0

    def action_bookmark(self) -> None:
        notes.add(self.out_dir, notes.Note(self._offset(), "bookmark"))
        self.poll()

    def action_note(self) -> None:
        self._note_t = self._offset()
        inp = self.query_one("#note-input", Input)
        inp.value = ""
        inp.display = True
        inp.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        if text:
            notes.add(self.out_dir, notes.Note(self._note_t, "note", text))
        self.action_cancel_note()
        self.poll()

    def action_cancel_note(self) -> None:
        inp = self.query_one("#note-input", Input)
        inp.value = ""
        inp.display = False

    def action_stop(self) -> None:
        hint = self.query_one("#hint", Static)
        now = time.monotonic()
        if self._stop_armed and now - self._stop_armed <= STOP_WINDOW and self.st:
            self._stop_armed = 0.0
            try:
                self.kill(int(self.st["pid"]), signal.SIGINT)
            except OSError:
                hint.update("recording already ended")
                self.notify("recording already ended", severity="warning")
                return
            hint.update("stopping… transcription starts automatically")
        else:
            self._stop_armed = now
            hint.update(Text("press s again to stop", style="bold #f5d90a"))

    def _pending(self) -> bool:
        return time.monotonic() - self._spawned < spawn.PENDING

    def _can_transcribe(self) -> bool:
        return (not self.done and not self.st and not self._pending()
                and not (self.out_dir / "transcript.md").exists() and spawn.has_audio(self.out_dir))

    def action_transcribe(self) -> None:
        if not self._can_transcribe():
            return
        try:
            spawn.spawn_transcribe(self.out_dir)
        except OSError as e:
            self.notify(f"could not start transcription: {e}", severity="error", markup=False)
            return
        self._spawned = time.monotonic()
        self.notify("transcribing (log: .transcribe.log)", markup=False)
        self.poll()

    def action_request_quit(self) -> None:
        if not self.recording:
            self.app.exit()
            return
        self.app.push_screen(ConfirmQuit(), lambda yes: self.app.exit() if yes else None)

    # tab keys

    def _switch(self, name: str) -> OptionList:
        self.query_one("#tabs", TabbedContent).active = f"tab-{name}"
        ol = self.query_one(f"#{name}", OptionList)
        if ol.highlighted is None and ol.option_count:
            ol.highlighted = 0
        ol.focus()
        return ol

    def _active(self) -> str:
        return self.query_one("#tabs", TabbedContent).active.removeprefix("tab-")

    def _current_line(self) -> str | None:
        name = self._active()
        idx = self.query_one(f"#{name}", OptionList).highlighted
        lines = self._lines.get(name, [])
        return lines[idx] if idx is not None and 0 <= idx < len(lines) else None

    def action_next_tab(self) -> None:
        self._switch(TABS[(TABS.index(self._active()) + 1) % len(TABS)])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        lines = self._lines.get(event.option_list.id or "", [])
        line = lines[event.option_index] if event.option_index < len(lines) else ""
        t = library.parse_ts(line)
        if t is not None:
            self._jump(t)

    def _jump(self, t: float) -> None:
        """Show Transcript with the last paragraph starting at or before `t` highlighted."""
        best = 0
        for i, ln in enumerate(self._lines["transcript"]):
            lt = library.parse_ts(ln)
            if lt is not None and lt <= t:
                best = i
        self._switch("transcript").highlighted = best

    def action_play(self) -> None:
        t = library.parse_ts(self._current_line() or "")
        if t is None:
            self.notify("no time on this line")
        elif not self.app.player.play(self.out_dir, t):
            self.notify("no audio to play", severity="warning")

    def action_stop_audio(self) -> None:
        self.app.player.stop()

    def action_copy_line(self) -> None:
        line = self._current_line()
        if line is not None:
            self.app.copy_to_clipboard(line)
            self.notify("copied line")

    def action_copy_tab(self) -> None:
        self.app.copy_to_clipboard("\n".join(self._lines.get(self._active(), [])))
        self.notify("copied tab")
