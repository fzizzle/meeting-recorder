"""meet: record a meeting's audio and transcribe it locally."""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import config, state

COMMANDS = {"record", "transcribe", "devices", "stop", "status", "use-headset", "tui", "library", "open",
            "-h", "--help"}


def route(argv: list[str], tty: bool) -> list[str]:
    """Pick the subcommand: an explicit one, else the TUI on a terminal, else `record`.
    `-d`/`--detach` always records in the background, as before the TUI."""
    if argv and argv[0] in COMMANDS:
        return argv
    if not tty or "-d" in argv or "--detach" in argv:
        return ["record", *argv]
    return ["tui", *argv]


def _add_transcribe_opts(p: argparse.ArgumentParser, cfg: dict) -> None:
    p.add_argument("--model", default=cfg["model"], help=f"Whisper model (default {cfg['model']})")
    p.add_argument("--langs", default=cfg["langs"], help=f"allowed languages, comma separated (default {cfg['langs']})")
    p.add_argument("--engine", default=cfg["engine"], choices=["auto", "gpu", "cpu"],
                   help=f"transcription engine (default {cfg['engine']}: GPU if available)")
    p.add_argument("--summary", default=cfg["summary"], choices=["auto", "off"],
                   help=f"write a local-LLM summary after transcribing (default {cfg['summary']})")
    p.add_argument("--llm-model", default=cfg["llm_model"], metavar="PATH",
                   help="GGUF model for the summary (default %(default)s)")


def _add_record_opts(p: argparse.ArgumentParser, cfg: dict) -> None:
    p.add_argument("name", nargs="?", help="optional meeting name for the folder")
    p.add_argument("--mic", default=cfg["mic"], help="mic source name (default: config, else system default)")
    p.add_argument("--output", default=cfg["output"],
                   help="output monitor for call audio (default: config, else system default)")
    p.add_argument("--dir", type=Path, default=Path(cfg["dir"]), help=f"where to save (default {cfg['dir']})")
    p.add_argument("-d", "--detach", action="store_true",
                   help="record in the background (then use meet status / meet stop)")
    p.add_argument("--no-transcribe", action="store_true", help="only record")
    _add_transcribe_opts(p, cfg)


def _spawn_recorder(argv: list[str], root: Path) -> Path | None:
    """Re-run `meet record` in its own session, logging to a file. Returns the
    meeting folder once it is recording, or None (log printed to stderr)."""
    root.mkdir(parents=True, exist_ok=True)
    # One log per spawn: back-to-back meetings must not truncate each other's log.
    fd, name = tempfile.mkstemp(prefix=f".meet-live-{dt.datetime.now():%Y-%m-%d_%H%M%S}-", suffix=".log",
                                dir=root)
    log = Path(name)
    env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
    with os.fdopen(fd, "w") as f:
        proc = subprocess.Popen(
            [sys.executable, "-m", "meeting_recorder", "record", *argv],
            stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True, env=env,
        )
    for _ in range(100):
        for st in state.read_all():
            if st.get("pid") == proc.pid and st.get("phase") == "recording":
                return Path(st["dir"])
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    print(log.read_text(), file=sys.stderr)
    return None


def _detach(argv: list[str], root: Path) -> int:
    """Record in the background and return once it is recording."""
    out_dir = _spawn_recorder(argv, root)
    if out_dir is None:
        return 1
    print(f"● Recording in the background → {out_dir}")
    print("  meet status -f   live levels        meet stop   stop + transcribe")
    return 0


def _recording_blocker() -> dict | None:
    """The running recording that prevents starting another, if any."""
    return state.recording()


def cmd_record(args: argparse.Namespace) -> int:
    from . import devices
    from .recorder import BOLD, DIM, RESET, YELLOW, Recorder

    running = _recording_blocker()
    if running:
        print(f"Already {running.get('phase', 'running')} (pid {running['pid']}): {running.get('dir')}\n"
              "Use `meet status` or `meet stop`.", file=sys.stderr)
        return 1
    if args.detach:
        argv = sys.argv[1:]
        if argv[:1] in (["record"], ["tui"]):
            argv = argv[1:]
        return _detach([a for a in argv if a not in ("-d", "--detach")], args.dir)

    mic = args.mic or devices.default_mic()
    monitor = args.output or devices.default_output_monitor()

    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    slug = re.sub(r"[^\w-]+", "-", args.name).strip("-") if args.name else ""
    out_dir = args.dir / (f"{stamp}_{slug}" if slug else stamp)
    base, n = out_dir, 2
    while out_dir.exists():
        out_dir = base.with_name(f"{base.name}-{n}")
        n += 1

    print(f"{BOLD}Mic (You):{RESET}   {devices.describe(mic)}")
    print(f"{BOLD}Call (Them):{RESET} {devices.describe(monitor)}")
    for w in devices.device_warnings(mic, monitor):
        print(f"{YELLOW}  ⚠ {w}{RESET}")
    print(f"{DIM}Set Teams/Zoom speaker + mic to 'Default' / 'Same as system' (or these devices).{RESET}")
    print(f"{BOLD}Saving to:{RESET}   {out_dir}\n")

    try:
        ok = Recorder(mic, monitor, out_dir).run()
        if not (out_dir / "you.flac").exists() and not (out_dir / "them.flac").exists():
            return 1
        if args.no_transcribe:
            print(f"Transcribe later with:  meet transcribe {out_dir}")
            return 0 if ok else 1
        return _transcribe(out_dir, args)
    finally:
        state.clear(out_dir)


def _transcribe(out_dir: Path, args: argparse.Namespace) -> int:
    from .engines import EngineUnavailable
    from .gpulock import gpu_lock
    from .llm import summarize_dir
    from .recorder import notify
    from .transcribe import transcribe_dir

    langs = [l.strip() for l in args.langs.split(",") if l.strip()]
    summary_path = None
    try:
        def on_wait(holder: str) -> None:
            print(f"queued (waiting for {holder})", flush=True)
            state.write(out_dir, phase="queued", progress=f"queued (waiting for {holder})")

        with gpu_lock(out_dir.name, on_wait=on_wait):
            state.write(out_dir, phase="transcribing", progress="loading model")
            md = transcribe_dir(out_dir, args.model, langs, args.engine,
                                on_status=lambda s: state.write(out_dir, phase="transcribing", progress=s))
            if args.summary != "off":
                state.write(out_dir, phase="summarizing", progress="writing summary")
                try:
                    summary_path = summarize_dir(
                        out_dir, Path(args.llm_model).expanduser(),
                        on_status=lambda s: state.write(out_dir, phase="summarizing", progress=s))
                except KeyboardInterrupt:
                    print(f"\nSummary cancelled; rerun:  meet transcribe {out_dir}")
                    return 130
                except Exception as e:
                    (out_dir / "summary.unavailable").write_text(f"{e}\n", encoding="utf-8")
                    print(f"summary unavailable: {e}; run scripts/build-llama-vulkan.sh", file=sys.stderr)
    except KeyboardInterrupt:
        print(f"\nTranscription cancelled. Audio is safe; rerun:  meet transcribe {out_dir}")
        return 130
    except EngineUnavailable as e:
        print(f"GPU engine unavailable: {e}\nRetry with --engine cpu:  meet transcribe --engine cpu {out_dir}",
              file=sys.stderr)
        return 1
    finally:
        state.clear(out_dir)
    print(f"\n✓ Transcript: {md}")
    notify("✓ Transcript ready", str(md))
    if summary_path:
        print(f"✓ Summary: {summary_path}")
        notify("✓ Summary ready", str(summary_path))
    return 0


def cmd_tui(args: argparse.Namespace) -> int:
    if args.detach:  # `meet tui -d`: same as `meet -d`
        return cmd_record(args)
    # Check the UI can load before starting a recording it would then abandon.
    import importlib.util
    if importlib.util.find_spec("textual") is None:
        print("The terminal UI needs Textual, which isn't installed in this environment.\n"
              "Reinstall with:  uv tool install -e . --reinstall\n"
              "Recording without the UI instead (Ctrl+C to stop).", file=sys.stderr)
        return cmd_record(args)
    running = state.recording()
    if running:
        out_dir = Path(running["dir"])
    else:
        argv = sys.argv[1:]
        if argv[:1] == ["tui"]:
            argv = argv[1:]
        out_dir = _spawn_recorder(argv, args.dir)
        if out_dir is None:
            return 1
    from . import tui

    return tui.run("meeting", out_dir, root=args.dir)


def cmd_library(args: argparse.Namespace) -> int:
    from . import tui

    return tui.run("library", root=args.dir)


def cmd_open(args: argparse.Namespace) -> int:
    folder = args.folder.expanduser().resolve()
    if not folder.is_dir():
        print(f"Not a folder: {folder}", file=sys.stderr)
        return 1
    from . import tui

    return tui.run("meeting", folder, root=args.dir)


def cmd_transcribe(args: argparse.Namespace) -> int:
    out_dir = args.folder.expanduser().resolve()
    if not out_dir.is_dir():
        print(f"Not a folder: {out_dir}", file=sys.stderr)
        return 1
    return _transcribe(out_dir, args)


def cmd_stop(args: argparse.Namespace) -> int:
    st = state.recording()
    if st:
        os.kill(st["pid"], signal.SIGINT)
        print(f"■ Stopping {st.get('dir')} — transcription starts automatically.")
        return 0
    others = state.read_all()
    if not others:
        print("Nothing is recording.")
        return 1
    if not args.force:
        st = others[0]
        print(f"Recording already stopped; now {st.get('phase')}: {st.get('progress', '')}\n"
              "(meet stop --force cancels the transcription; the audio stays safe)")
        return 1
    for st in others:
        os.kill(st["pid"], signal.SIGINT)
        print(f"■ Stopping {st.get('dir')} — transcription starts automatically.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from .recorder import _bar

    prev = 0
    try:
        while True:
            states = state.read_all()
            if not states:
                print("\rNothing is recording.\033[K")
                return 0
            lines = []
            for st in states:
                if st.get("phase") == "recording":
                    line = (f"● REC {st.get('elapsed', '')}   You {_bar(st.get('you_db', -90))}   "
                            f"Them {_bar(st.get('them_db', -90))}  {st.get('warning', '')}")
                else:
                    line = st.get("progress") or st.get("phase", "")
                lines.append(f"{Path(st.get('dir', '')).name}  {line}")
            if prev:
                sys.stdout.write(f"\033[{prev}F\033[J")
            sys.stdout.write("".join(f"{ln}\033[K\n" for ln in lines))
            sys.stdout.flush()
            if not args.follow:
                return 0
            prev = len(lines)
            time.sleep(0.5)
    except KeyboardInterrupt:
        print()
        return 0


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
    print(f"\n* = system default.  Saved defaults go in {config.CONFIG_FILE}")
    return 0


def cmd_use_headset(_: argparse.Namespace) -> int:
    from . import devices

    hs = devices.headsets()
    if not hs:
        print("No headset (device with both mic and output) found.", file=sys.stderr)
        return 1
    mic, monitor, desc = hs[0]
    path = config.save(mic=mic, output=monitor)
    print(f"Saved {desc} as mic and call output for `meet` → {path}\n"
          "Make sure Teams/Zoom also uses this headset for speaker and mic.")
    return 0


def main() -> None:
    cfg = config.load()
    parser = argparse.ArgumentParser(prog="meet", description="Record a meeting and transcribe it locally.")
    sub = parser.add_subparsers(dest="cmd")

    rec = sub.add_parser("record", help="record now (default command)")
    _add_record_opts(rec, cfg)
    rec.set_defaults(func=cmd_record)

    tui = sub.add_parser("tui")  # hidden: what bare `meet` runs on a terminal
    _add_record_opts(tui, cfg)
    tui.set_defaults(func=cmd_tui)

    tr = sub.add_parser("transcribe", help="(re)transcribe a recorded meeting folder")
    tr.add_argument("folder", type=Path)
    _add_transcribe_opts(tr, cfg)
    tr.set_defaults(func=cmd_transcribe)

    lib = sub.add_parser("library", help="browse past meetings and search their transcripts")
    lib.set_defaults(func=cmd_library, dir=Path(cfg["dir"]))

    op = sub.add_parser("open", help="open a meeting folder in the terminal UI")
    op.add_argument("folder", type=Path)
    op.set_defaults(func=cmd_open, dir=Path(cfg["dir"]))

    sp = sub.add_parser("stop", help="stop the running recording (then it transcribes)")
    sp.add_argument("--force", action="store_true", help="also cancel a running transcription")
    sp.set_defaults(func=cmd_stop)

    stt = sub.add_parser("status", help="show the running recording / transcription")
    stt.add_argument("-f", "--follow", action="store_true", help="keep updating (Ctrl+C quits; recording continues)")
    stt.set_defaults(func=cmd_status)

    sub.add_parser("devices", help="list audio devices").set_defaults(func=cmd_devices)
    sub.add_parser("use-headset", help="save your headset as default mic + call output").set_defaults(
        func=cmd_use_headset)

    sub.metavar = "{" + ",".join(c for c in sub.choices if c != "tui") + "}"
    argv = route(sys.argv[1:], sys.stdin.isatty() and sys.stdout.isatty())
    args = parser.parse_args(argv)
    sys.exit(args.func(args))
