"""The microphone logo: red while recording, grey when idle."""

from __future__ import annotations

from rich.text import Text

LOGO: list[str] = ["  ╭───╮", "  │▒▒▒│", "  │▒▒▒│", "  ╰─┬─╯", "   ─┴─"]
RED = "#e5484d"
GREY = "#8b949e"


def logo(recording: bool) -> Text:
    return Text("\n".join(LOGO), style=RED if recording else GREY)


def banner(recording: bool, subtitle: str, status: str) -> Text:
    """The logo with the bold `meet` wordmark, a subtitle and a status line to its right."""
    right = ["", Text("meet", style="bold"), Text(subtitle), Text(""), Text(status, style="dim")]
    colour = RED if recording else GREY
    width = max(len(line) for line in LOGO) + 3
    out = Text()
    for i, (line, r) in enumerate(zip(LOGO, right)):
        if i:
            out.append("\n")
        out.append(line.ljust(width), style=colour)
        out.append_text(r if isinstance(r, Text) else Text(r))
    return out
