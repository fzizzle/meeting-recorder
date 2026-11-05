"""PipeWire/PulseAudio device discovery via pactl."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass


@dataclass
class Source:
    name: str
    description: str
    is_monitor: bool


def _pactl(*args: str) -> str:
    return subprocess.run(
        ["pactl", *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def list_sources() -> list[Source]:
    data = json.loads(_pactl("--format=json", "list", "sources"))
    return [
        Source(
            name=s["name"],
            description=s.get("description", s["name"]),
            is_monitor=s["name"].endswith(".monitor"),
        )
        for s in data
    ]


def default_mic() -> str:
    return _pactl("get-default-source")


def default_output_monitor() -> str:
    return _pactl("get-default-sink") + ".monitor"


def output_monitors() -> list[str]:
    return [s.name for s in list_sources() if s.is_monitor]


def describe(name: str) -> str:
    for s in list_sources():
        if s.name == name:
            return s.description
    return name
