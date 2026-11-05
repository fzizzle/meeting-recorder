"""The `meet` Textual app: a meeting screen and the library."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Footer, Static

from ..playback import Player
from .meeting import MeetingScreen


class LibraryScreen(Screen):
    """Placeholder until the library screen lands."""

    BINDINGS = [Binding("escape", "back", "back to meeting")]

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root

    def compose(self) -> ComposeResult:
        yield Static(f"Library: {self.root}")
        yield Footer()

    def action_back(self) -> None:
        if len(self.app.screen_stack) > 2:
            self.app.pop_screen()


class MeetApp(App):
    TITLE = "meet"
    BINDINGS = [Binding("L", "library", "library"), Binding("q", "quit", "quit")]

    def __init__(self, screen: str, out_dir: Path | None, root: Path,
                 kill: Callable[[int, int], None]) -> None:
        super().__init__()
        self.start, self.out_dir, self.root, self.kill = screen, out_dir, root, kill
        self.player = Player()

    def on_mount(self) -> None:
        if self.start == "meeting" and self.out_dir is not None:
            self.push_screen(MeetingScreen(self.out_dir, self.kill))
        else:
            self.push_screen(LibraryScreen(self.root))

    def action_library(self) -> None:
        if not isinstance(self.screen, LibraryScreen):
            self.push_screen(LibraryScreen(self.root))
