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


def _card(name: str) -> str:
    """'alsa_input.usb-HP_X-00.mono-fallback' -> 'usb-HP_X-00' (same for outputs/monitors)."""
    for prefix in ("alsa_input.", "alsa_output."):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name.removesuffix(".monitor").rsplit(".", 1)[0]


def headsets() -> list[tuple[str, str, str]]:
    """Devices that have both a mic and an output (headsets): (mic, monitor, description)."""
    srcs = list_sources()
    outs = {_card(s.name): s for s in srcs if s.is_monitor and s.name.startswith("alsa_output.")}
    found = []
    for s in srcs:
        if not s.is_monitor and s.name.startswith("alsa_input.") and _card(s.name) in outs:
            found.append((s.name, outs[_card(s.name)].name, s.description))
    # USB/Bluetooth headsets before built-in sound cards
    return sorted(found, key=lambda h: not h[0].startswith(("alsa_input.usb-", "bluez")))


def device_warnings(mic: str, monitor: str) -> list[str]:
    """Hints when the chosen devices look wrong for a headphone call."""
    warnings = []
    hs = headsets()
    mic_is_headset = any(m == mic for m, _, _ in hs)
    looks_like_camera = any(w in describe(mic).lower() for w in ("brio", "webcam", "camera", "c920", "c922"))
    if hs and not mic_is_headset and looks_like_camera:
        m, _, desc = hs[0]
        warnings.append(f"Mic is a webcam ({describe(mic)}). Headset mic available: {desc}\n"
                        f"      use it with:  meet use-headset   (saves it as default)")
    if hs and mic_is_headset:
        mon = next(o for m, o, _ in hs if m == mic)
        if mon != monitor:
            warnings.append(f"Mic is the headset but call audio is recorded from {describe(monitor)}.\n"
                            f"      If the call plays in the headset, use:  meet use-headset")
    return warnings
