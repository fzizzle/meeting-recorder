"""meet: record a meeting's audio and transcribe it locally."""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys
from pathlib import Path

DEFAULT_ROOT = Path(os.environ.get("MEET_DIR", Path.home() / "Meetings"))
DEFAULT_MODEL = os.environ.get("MEET_MODEL", "large-v3-turbo")
DEFAULT_LANGS = os.environ.get("MEET_LANGS", "en,fr")


def _add_transcribe_opts(p: argparse.ArgumentParser) -> None:
    p.add_argument("--model", default=DEFAULT_MODEL, help=f"Whisper model (default {DEFAULT_MODEL})")
    p.add_argument("--langs", default=DEFAULT_LANGS, help=f"allowed languages, comma separated (default {DEFAULT_LANGS})")


def cmd_record(args: argparse.Namespace) -> int:
    from . import devices
    from .recorder import BOLD, DIM, RESET, Recorder

    mic = args.mic or devices.default_mic()
    monitor = args.output or devices.default_output_monitor()

    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    slug = re.sub(r"[^\w-]+", "-", args.name).strip("-") if args.name else ""
    out_dir = args.dir / (f"{stamp}_{slug}" if slug else stamp)
    base, n = out_dir, 2
    while out_dir.exists():
        out_dir = base.with_name(f"{base.name}-{n}")
        n += 1

    print(f"{BOLD}Mic (You):{RESET}  {devices.describe(mic)}")
    print(f"{BOLD}Call (Them):{RESET} {devices.describe(monitor)}")
    print(f"{DIM}Set Zoom/Teams speaker + mic to 'Same as system' (or these devices). "
          f"Change with --mic / --output, list with: meet devices{RESET}")
    print(f"{BOLD}Saving to:{RESET}  {out_dir}\n")

    ok = Recorder(mic, monitor, out_dir).run()
    if not (out_dir / "you.flac").exists() and not (out_dir / "them.flac").exists():
        return 1
    if args.no_transcribe:
        print(f"Transcribe later with:  meet transcribe {out_dir}")
        return 0 if ok else 1
    return _transcribe(out_dir, args)


def _transcribe(out_dir: Path, args: argparse.Namespace) -> int:
    from .recorder import notify
    from .transcribe import transcribe_dir

    langs = [l.strip() for l in args.langs.split(",") if l.strip()]
    try:
        md = transcribe_dir(out_dir, args.model, langs)
    except KeyboardInterrupt:
        print(f"\nTranscription cancelled. Audio is safe; rerun:  meet transcribe {out_dir}")
        return 130
    print(f"\n✓ Transcript: {md}")
    notify("✓ Transcript ready", str(md))
    return 0


def cmd_transcribe(args: argparse.Namespace) -> int:
    out_dir = args.folder.expanduser().resolve()
    if not out_dir.is_dir():
        print(f"Not a folder: {out_dir}", file=sys.stderr)
        return 1
    return _transcribe(out_dir, args)


def cmd_devices(_: argparse.Namespace) -> int:
    from . import devices

    mic, mon = devices.default_mic(), devices.default_output_monitor()
    print("Microphones (use with --mic):")
    for s in devices.list_sources():
        if not s.is_monitor:
            print(f"  {'*' if s.name == mic else ' '} {s.name}\n      {s.description}")
    print("\nOutputs (use with --output):")
    for s in devices.list_sources():
        if s.is_monitor:
            print(f"  {'*' if s.name == mon else ' '} {s.name}\n      {s.description}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="meet", description="Record a meeting and transcribe it locally.")
    sub = parser.add_subparsers(dest="cmd")

    rec = sub.add_parser("record", help="record now (default command)")
    rec.add_argument("name", nargs="?", help="optional meeting name for the folder")
    rec.add_argument("--mic", help="mic source name (default: system default mic)")
    rec.add_argument("--output", help="output monitor to record call audio from (default: system default output)")
    rec.add_argument("--dir", type=Path, default=DEFAULT_ROOT, help=f"where to save (default {DEFAULT_ROOT})")
    rec.add_argument("--no-transcribe", action="store_true", help="only record")
    _add_transcribe_opts(rec)
    rec.set_defaults(func=cmd_record)

    tr = sub.add_parser("transcribe", help="(re)transcribe a recorded meeting folder")
    tr.add_argument("folder", type=Path)
    _add_transcribe_opts(tr)
    tr.set_defaults(func=cmd_transcribe)

    dv = sub.add_parser("devices", help="list audio devices")
    dv.set_defaults(func=cmd_devices)

    argv = sys.argv[1:]
    if not argv or argv[0] not in {"record", "transcribe", "devices", "-h", "--help"}:
        argv = ["record", *argv]
    args = parser.parse_args(argv)
    sys.exit(args.func(args))
