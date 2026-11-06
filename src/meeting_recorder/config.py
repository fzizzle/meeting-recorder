"""Settings: command-line flag > environment variable > config file > default.

Config file: ~/.config/meet/config.toml, e.g.

    mic = "alsa_input.usb-HP__Inc_HyperX_Cloud_III_S_Wireless_VNH5480MVM-00.mono-fallback"
    output = "alsa_output.usb-HP__Inc_HyperX_Cloud_III_S_Wireless_VNH5480MVM-00.analog-stereo.monitor"
    langs = "en,fr"
    model = "large-v3-turbo"
    engine = "auto"   # auto | gpu | cpu
    dir = "~/Meetings"
    summary = "auto"  # auto | off: write summary.md with a local LLM after transcribing
    llm_model = "~/.local/share/meet/models/Qwen3.8-27B-GSQ-RCO-IQ2_S-mtp.gguf"
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

CONFIG_FILE = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "meet/config.toml"

DEFAULTS = {
    "mic": None,
    "output": None,
    "langs": "en,fr",
    "model": "large-v3-turbo",
    "engine": "auto",
    "dir": str(Path.home() / "Meetings"),
    "summary": "auto",
    "llm_model": str(Path.home() / ".local/share/meet/models/Qwen3.8-27B-GSQ-RCO-IQ2_S-mtp.gguf"),
}


def load() -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update({k: v for k, v in tomllib.loads(CONFIG_FILE.read_text()).items() if k in DEFAULTS})
    except FileNotFoundError:
        pass
    for key in DEFAULTS:
        env = os.environ.get(f"MEET_{key.upper()}")
        if env:
            cfg[key] = env
    cfg["dir"] = str(Path(cfg["dir"]).expanduser())
    cfg["llm_model"] = str(Path(cfg["llm_model"]).expanduser())
    return cfg


def save(**updates) -> Path:
    """Write/merge simple string keys into the config file."""
    current: dict = {}
    try:
        current = tomllib.loads(CONFIG_FILE.read_text())
    except FileNotFoundError:
        pass
    current.update({k: v for k, v in updates.items() if v is not None})
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text("".join(f'{k} = "{v}"\n' for k, v in current.items()))
    return CONFIG_FILE
