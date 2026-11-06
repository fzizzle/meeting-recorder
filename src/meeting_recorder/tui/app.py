"""The `meet` Textual app: a meeting screen and the library."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from textual.app import App
from textual.binding import Binding

from ..playback import Player
from .library import LibraryScreen
from .meeting import MeetingScreen

__all__ = ["LibraryScreen", "MeetApp"]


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
        """Go back to the library below this screen, or open one."""
        stack = self.screen_stack
        idx = next((i for i in range(len(stack) - 1, -1, -1) if isinstance(stack[i], LibraryScreen)), None)
        if idx is None:
            self.push_screen(LibraryScreen(self.root))
            return
        for _ in range(len(stack) - 1 - idx):
            self.pop_screen()
