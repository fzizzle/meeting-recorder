<img src="assets/icon.svg" width="64" height="64" alt="">

# meeting recorder

Record a meeting's audio (Zoom, Teams, browser calls, anything) and get a
timestamped transcript. Everything runs locally: no cloud, no accounts.

## Use

```sh
meet                     # start recording (Ctrl+C to stop, then it transcribes)
meet "client sync"       # same, with a name in the folder
meet -d "client sync"    # record in the background ...
meet status -f           # ... watch live levels from any terminal
meet stop                # ... stop it (transcription starts automatically)
meet use-headset         # save your headset as the default mic + call output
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
* **Transcription engine:** `large-v3-turbo` on the **GPU** via
  [whisper.cpp](https://github.com/ggml-org/whisper.cpp) + Vulkan (`whisper-server`,
  model kept loaded): about 17× real time on an RX 9070 XT, so a 20-minute call takes
  ~1¼ min. Falls back to [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
  on the CPU (~1.5–4× real time) if the GPU build is missing. `--engine gpu|cpu` forces one.
  * Speech is split at pauses (Silero VAD) into utterances of up to 20 s, each decoded on its own.
  * Language is detected per utterance and restricted to English or French,
    so mixed-language meetings stay in the language spoken (not translated).
  * Repair pass: if Whisper skips the end of an utterance (it happens when the
    language changes inside it), the rest is transcribed again on its own.
  * Common Whisper hallucinations ("Sous-titrage…", "Thanks for watching") are dropped.

## Options / env

| flag | env | default |
| --- | --- | --- |
| `--mic` | `MEET_MIC` | system default mic (or `meet use-headset`) |
| `--output` | `MEET_OUTPUT` | system default output's monitor |
| `--engine` | `MEET_ENGINE` | `auto` (GPU if available, else CPU) |
| `--model` | `MEET_MODEL` | `large-v3-turbo` (try `large-v3` for max accuracy, ~2–3× slower) |
| `--langs` | `MEET_LANGS` | `en,fr` |
| `--dir` | `MEET_DIR` | `~/Meetings` |
| `--no-transcribe` | | transcribe later with `meet transcribe` |

Settings can also live in `~/.config/meet/config.toml` (`mic`, `output`, `engine`,
`model`, `langs`, `dir`); flags override env vars, which override the file.

## Install

```sh
uv tool install -e .                 # puts `meet` in ~/.local/bin
scripts/build-whisper-vulkan.sh      # GPU engine: builds whisper.cpp + Vulkan (no sudo), downloads the model
```

Without the GPU build, `meet` uses the CPU engine; its model (~1.6 GB) downloads on
first use to `~/.cache/huggingface`. The GPU build lives in `~/.local/src/whisper.cpp`
(override with `MEET_WHISPER_CPP`).

## Known limits

* Everyone on the remote side is "Them" (no per-person speaker separation yet).
* A language switch with no pause at all (same breath, or someone cutting in
  instantly) can still come out translated into the other language.
* Call audio is captured after the system volume knob; very low volume still
  works (audio is normalised before transcription) but keep it reasonable.
