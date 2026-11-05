<img src="assets/icon.svg" width="64" height="64" alt="">

# meeting recorder

Record a meeting's audio (Zoom, Teams, browser calls, anything) and get a
timestamped transcript. Everything runs locally: no cloud, no accounts.

## Use

```sh
meet                     # start recording (Ctrl+C to stop, then it transcribes)
meet "client sync"       # same, with a name in the folder
meet devices             # list mics / outputs
meet transcribe ~/Meetings/2026-11-05_1430   # re-run transcription on a folder
```

While recording the terminal shows `● REC`, the elapsed time and live level
bars for **You** (your mic) and **Them** (whatever your computer plays). A
desktop notification fires on start, stop and when the transcript is ready.

Each meeting gets a folder in `~/Meetings/`:

| file | what |
| --- | --- |
| `you.flac`, `them.flac` | raw audio, mic and call kept separate |
| `transcript.md` | paragraphs `**[hh:mm:ss] You/Them:** …`, ready to paste into an LLM |
| `transcript.srt` | subtitles (for when video is added) |
| `transcript.json` | every segment with start/end/speaker/language |

## Before a call

* **Headphones.** The mic then only hears you, so You/Them labels stay clean.
* Set the app's **speaker and microphone to "Same as system"** (Zoom: Settings → Audio;
  Teams: Settings → Devices), or point `meet` at the devices the app uses:
  `meet --mic <source> --output <sink>.monitor` (names from `meet devices`).
* Check that the **You** bar moves when you speak and **Them** moves when others speak.

## How it works

* **Recording:** one `ffmpeg` process reads the default mic and the default
  output's monitor from PipeWire/PulseAudio and writes two FLAC files. Packets
  are flushed continuously, so a crash loses at most a fraction of a second.
* **Transcription:** [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
  `large-v3-turbo` (int8, CPU), about 4× real time on a Ryzen 7 7800X3D
  (a 1-hour call takes ~15 min to transcribe).
  * Speech is split at pauses (Silero VAD) into utterances of up to 20 s.
  * Language is detected per utterance and restricted to English or French,
    so mixed-language meetings stay in the language spoken (not translated).
  * Repair pass: if Whisper skips the end of an utterance (it happens when the
    language changes inside it), the rest is transcribed again on its own.
  * Common Whisper hallucinations ("Sous-titrage…", "Thanks for watching") are dropped.

## Options / env

| flag | env | default |
| --- | --- | --- |
| `--model` | `MEET_MODEL` | `large-v3-turbo` (try `large-v3` for max accuracy, ~2–3× slower) |
| `--langs` | `MEET_LANGS` | `en,fr` |
| `--dir` | `MEET_DIR` | `~/Meetings` |
| `--no-transcribe` | | transcribe later with `meet transcribe` |

## Install

```sh
uv tool install -e .     # puts `meet` in ~/.local/bin
```

The Whisper model (~1.6 GB) is downloaded on first use to `~/.cache/huggingface`.

## Known limits

* Everyone on the remote side is "Them" (no per-person speaker separation yet).
* A language switch with no pause at all (same breath, or someone cutting in
  instantly) can still come out translated into the other language.
* Call audio is captured after the system volume knob; very low volume still
  works (audio is normalised before transcription) but keep it reasonable.
