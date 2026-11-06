# `meet` terminal UI and local summaries: design

Date: 2026-11-05 · Status: draft for review

## Why

A call today means juggling commands across terminals: `meet -d` to start, `meet status -f`
to watch the levels and `meet stop` to finish. Nothing useful shows up until transcription has
finished, and even then you only get a transcript. Typing plain `meet` should open one
full-screen terminal view that follows a meeting from start to finish:

1. recording,
2. transcribing,
3. a summary that **appears automatically**,
4. reading back the transcript and audio.

The summary is written by a local LLM on the same GPU, so the "everything runs locally"
promise holds.

## Goals

- `meet` (no subcommand) opens the TUI and **starts recording immediately**; there is no home
  screen first. It uses **layout A**: one meeting fills the screen, and the library sits on a
  separate screen.
- To browse without recording, `meet library` opens the TUI on the library, and
  `meet open <folder>` opens it on one meeting (my call).
- During the call, the screen shows:
  - the logo,
  - `● REC` and the elapsed time,
  - live You/Them level bars, with a warning when either side stays silent (the existing
    60 s rule),
  - the device names,
  - the bookmarks and notes taken so far.
- Keys during the call:
  - `b` adds a bookmark at the current time,
  - `n` opens a one-line note field (Enter saves it at the time the field was opened, Esc cancels),
  - `s` stops, then transcription starts.
- After stop:
  - transcription progress shows with its ETA (the existing `rate`/`eta` numbers),
  - then a local LLM writes the summary,
  - the summary view opens by itself when the summary is ready.
- The meeting view has three tabs (`tab` switches): **Summary**, **Transcript**, **Audio**.
  - On any line with a `[hh:mm:ss]`, `Enter` jumps to that point in the transcript.
  - On any such line, `p` plays the audio from there.
  - `y` copies the current section or line.
- A **library** screen (`L`) lists past meetings in `~/Meetings`. Enter opens one in the
  meeting view, and `/` searches all transcripts.
- The summary is checked in code: any date whose weekday doesn't match the calendar is
  flagged with `⚠` in the summary (see "Date check").

## Non-goals (for now)

- Speaker separation inside "Them", and video (sections 4 and 5 of `docs/improvement-plan.md`).
- Editing transcripts or summaries in the TUI.
- Renaming or deleting meetings in the TUI.
- A settings screen; settings stay in flags, env vars and `config.toml`.
- Cloud LLMs, or any network call apart from the one-time model download.
- A tray or waybar indicator.

## Anti-goals: failure even if it "works"

- **A TUI crash, a closed terminal or an LLM failure loses or corrupts audio.** Recording must
  survive the UI going away, as `meet -d` does today.
- A summary failure blocks or hides the transcript. The transcript is always the main
  result, and the summary is extra.
- The automatic summary overwrites a `summary.md` the user wrote by hand.
  (`~/Meetings/2026-11-05_1800_teams-call/summary.md` is one.)
- Scripted use breaks. `meet record`, `meet -d`, `stop`, `status`, `transcribe`, `devices` and
  `use-headset` keep their current behaviour and output.

## Decided by the user

- **Layout A** (full-screen meeting, separate library), as in the mockup below.
- **Logo: the classic microphone + "meet" wordmark** (5 lines, drawn with box characters).
  It is grey when idle and red while recording:

  ```
    ╭───╮
    │▒▒▒│   meet
    │▒▒▒│   local meeting recorder        (while recording: meeting name)
    ╰─┬─╯
     ─┴─     idle · GPU ready             (while recording: You/Them levels)
  ```

- **The summary appears automatically** after transcription. It doesn't wait for a key press.
- **`meet` records immediately**, with no home screen first. The "idle" logo state only shows
  in `meet library` and `meet open`.
- **Back-to-back meetings:** a new recording always starts right away, even while the previous
  meeting is still transcribing or summarizing. The new meeting is transcribed after it ends,
  once the previous meeting's GPU work has finished. (Interpretation of the user's answer:
  "start recording then transcribe after the second meeting is done".)
- **LLM: Qwen3.8-27B GSQ-RCO IQ2_S, MTP build**
  (`ISTA-DASLab/Qwen3.8-27B-GSQ-RCO-GGUF`, file `Qwen3.8-27B-GSQ-RCO-IQ2_S-mtp.gguf`,
  9.6 GB), on llama.cpp with Vulkan. Ternary Bonsai 2 was tried and dropped because it got
  dates wrong. The user prefers small models.

### Mockups (layout A, approved)

Recording:

```
● REC 00:12:47  teams-call                         GPU ready · ~/Meetings/2026-11-05_1800
  You  ██████████████▌·············  -18 dB
  Them █████████████████████▊······  -12 dB
  Bookmarks
  ★ 00:08:11  deadline 15 Nov
  ★ 00:12:30  grading review Fri 13
  note› send the soft message to the group tonight▌
 b bookmark  n note  s stop & transcribe  L library
```

(The approved mockup also showed `m` "mute marker". It was never discussed, so it is left
out; see "Left to the builder".) The logo sits above or beside this header, at the builder's
choice of exact placement.

After stop:

```
teams-call · 5 Nov 18:00 · 20:48         [Summary]  Transcript   Audio
────────────────────────────────────────────────────────────────────────
 transcript ████████████████████████ done 1:14    summary ██████████▌······· writing…
 ## Action items
 • You: submit each member's evaluation form by Thu 12 Nov night   [00:12:59]
 ...
 • ⚠ Fri 14 Nov  weekday doesn't match the date: check             [00:17:25]
 ↑↓ move  ⏎ jump to line  p play audio  y copy  tab switch view  L library
```

## Summary engine (measured 2026-11-05 on the RX 9070 XT)

These settings come from about 30 runs on the 20-minute 2026-11-05 call. A summary took about
17 s, plus about 4 s to load the model. Prompt processing ran at about 1100 tok/s and
generation at about 75 tok/s, with an MTP acceptance rate of about 0.71.

- **Server:**
  `llama-server -m <model> -ngl 999 -c 32768 -fa on -np 1 -ub 1024 -b 2048 --spec-type draft-mtp --spec-draft-n-max 3 --jinja --host 127.0.0.1 --port <free>`.
  It is started for the summary and stopped right after, the same way `GpuEngine` handles
  whisper-server. Whisper must be closed first: both models together would not fit in 16 GB.
  `transcribe_dir` already closes it in `finally`.
- **Request:** `/v1/chat/completions` with thinking off
  (`chat_template_kwargs: {enable_thinking: false}`), `temperature 0.3`, `top_p 0.8`,
  `top_k 20`, `max_tokens 3000`.
- **Prompt:** the tested one is in "Appendix: prompt". It includes the meeting date and a
  22-day weekday calendar starting that day, which fixed most weekday-to-date mistakes.
- **Rejected, so don't retry them blindly:**
  - thinking mode (about 15k tokens and about 6 min),
  - `ngram-mod` speculation (no gain),
  - MTP draft lengths 2, 4 and 6 (all slower),
  - q8 KV cache, ubatch or context-size changes (no measurable effect),
  - a "never infer a date" rule, which made the model drop real items.
- **Known flaw:** in about half the runs the model puts a wrong date on a vague "Friday"
  (it wrote "Fri 14 Nov" when the 14th is a Saturday). The date check below is the fix.
- **Input size:** a 1-hour call is about 15–18k tokens, which fits in `-c 32768`.
  - Calls longer than about 1h45 may not fit. The builder chooses what to do then: chunk the
    transcript and merge, or truncate with a visible warning.
  - Either way, a call too long to fit must never crash the summary.

### Date check

After generation, find every `Ddd DD Mon` (and `Ddd, DD Mon`) in the summary. Resolve it
against the meeting year. If the weekday is wrong, prefix the line with `⚠` and append
"weekday doesn't match the date: check". Do not auto-correct it. This is a pure function, so
unit-test it.

### Setup

- Add a `scripts/build-llama-vulkan.sh`, the twin of `build-whisper-vulkan.sh`. It should:
  - clone `ggml-org/llama.cpp` to `~/.local/src/llama.cpp` (overridable by `MEET_LLAMA_CPP`),
  - build `llama-server` with `-DGGML_VULKAN=ON`, reusing the local Vulkan/SPIRV headers prefix,
  - download the model to `~/.local/share/meet/models/` if it is missing.
- The model is currently at `~/.cache/meet-spike/models/Qwen3.8-27B-GSQ-RCO-IQ2_S-mtp.gguf`.
  Move it to the new location rather than downloading it again, then remove `~/.cache/meet-spike`.
- New config keys, following the same flag > env > `config.toml` rule:
  - `summary = "auto" | "off"` (default `auto`),
  - `llm_model` (path to the model file; default is the path above).
- **No LLM, or the summary fails:** the TUI shows the transcript plus a one-line note
  ("summary unavailable: <reason>; run scripts/build-llama-vulkan.sh"), and the exit code stays 0.

## Files written to the meeting folder

- `summary.md`: the generated summary. Its first line is `<!-- generated by meet: <model>, <date> -->`.
  - `meet` only overwrites a `summary.md` that starts with that marker.
  - Otherwise it writes `summary.generated.md` and leaves the user's file alone.
- `notes.jsonl`: bookmarks and notes, one JSON object per line
  (`{"t": seconds_from_start, "kind": "bookmark"|"note", "text": ...}`).
  - Each line is appended and flushed straight away, so a crash keeps them.
- `transcript.md`: bookmarks and notes are merged in at their timestamps, as
  `**[hh:mm:ss] ★ Bookmark**` and `**[hh:mm:ss] ★ Note:** text`.
  - The summary prompt receives the merged transcript, so notes can feed the action items.
  - `transcript.json` and `.srt` stay speech-only.

## Process model: my call, check it

The TUI is only a window onto the work. Recording, transcription and summary run in the
existing detached `meet record` process (the `_detach` path), which already writes its live
state to `$XDG_RUNTIME_DIR/meet-recorder.json`. As a result:

- Closing the TUI or a crash in it never stops a recording, so the audio-first rule holds.
- `meet` opens the TUI and starts a detached recording. Running `meet` while a recording is
  already going **attaches** to that recording instead of failing, unlike today's "Already
  recording" message. See "More than one meeting at a time" for meetings still processing.
- `s` in the TUI does what `meet stop` does (SIGINT to the pid in the state file).
- The background process moves through `recording → transcribing → summarizing → done`. It
  writes `progress` for each phase, which the TUI already knows how to read.
- **State-file changes needed:**
  - add `started_at` (epoch seconds) so the TUI can stamp bookmarks and notes,
  - add `you_db`/`them_db` as today,
  - add a `phase` for `summarizing`.
  - The TUI appends to `notes.jsonl` itself, so no IPC to the recorder is needed.
- **After `done`:** the background process removes the state file as it does today. It sends a
  desktop notification ("✓ Summary ready") in addition to the existing ones.
- **Every path writes the summary** (my call): `meet`, `meet record`, `meet -d` and
  `meet transcribe`, unless `summary = off`. It lives in the shared `_transcribe` path.
  - Existing output stays the same apart from the added summary lines and the
    `summarizing` phase in `status`.
  - This is the one deliberate change to scripted behaviour. The anti-goal on scripted use
    covers flags, exit codes and files, not the extra step.
- **Argument routing** (my call):
  - When stdout is a terminal, bare `meet`, `meet <name>` and `meet --flags…` open the TUI.
    They take the same flags as `meet record`.
  - When stdout is not a terminal, they behave exactly as today (foreground `record`).
  - `meet record …` is always the plain foreground recorder.

### More than one meeting at a time (user decision; mechanism is my call)

- **One recording at a time; any number of meetings processing.**
  - A second `meet` while a meeting is *recording* attaches to it.
  - A `meet` while earlier meetings are only *transcribing* or *summarizing* starts a new
    recording right away.
- **State becomes per meeting.** Use one JSON file per meeting process in
  `$XDG_RUNTIME_DIR/meet/<folder-name>.json`, in place of the single `meet-recorder.json`.
  - `meet status` lists all of them.
  - `meet stop` stops the one that is recording; `--force` keeps its meaning.
  - The TUI and the library read all of them.
- **GPU queue.** Transcription and summary hold an exclusive `flock` on
  `$XDG_RUNTIME_DIR/meet/gpu.lock` for the whole whisper-then-LLM sequence of one meeting.
  - A meeting that stops while another holds the lock shows `queued (waiting for <folder>)`.
  - It starts on its own once the lock is free.
  - The lock is released if the process dies, so a crash can't wedge the queue.
- Recording never takes the lock. ffmpeg capture is CPU-only and must never wait on the GPU.

## Library screen: my call, check it

- One row per folder in `~/Meetings`, newest first. Each row shows:
  - date and time,
  - name (the folder slug),
  - duration (from the transcript header, or `?`),
  - status: `● REC`, `queued`, `transcribing`, `summarizing`, `✓ summary`,
    `transcript only` or `audio only`.
- `/` searches by plain case-insensitive substring across every `transcript.md`. Results are
  `folder · [hh:mm:ss] line`, and Enter opens that meeting at that line.
- Enter on a meeting with audio but no transcript offers to transcribe it (`t`).

## Audio tab and playback: my call, check it

- `p` on any timestamped line plays both tracks mixed, starting 2 s before that time:
  `ffplay -nodisp -autoexit -ss <t>` over an `amix` of `you.flac` and `them.flac`.
- `space` stops playback. Starting new playback stops the old one.
- The Audio tab is a simple list: the timeline of bookmarks and notes, plus each transcript
  paragraph's start. There's no waveform. Choose an `mpv` or `ffplay` dependency to suit;
  `ffmpeg` is already required.

## Constraints

- Python ≥ 3.12, packaged with uv. `meet` stays one command (`uv tool install -e .`).
- **TUI toolkit: Textual** (my call, because the project is already Python). Add it as a
  dependency. Keep TUI imports lazy so the scripted subcommands stay fast.
- Linux, PipeWire/PulseAudio, AMD GPU with Vulkan (RADV). The GPU must never be required:
  the CPU transcription fallback stays, and without the LLM there's simply no summary.
- Tests: there are none today. Add `pytest`, with tests for:
  - the date check,
  - the calendar and prompt builder,
  - the notes merge into `transcript.md`,
  - the overwrite guard for `summary.md`,
  - library folder status detection.
  - TUI screens can use Textual's `Pilot` where it's cheap. Don't load the real models in tests.

## Left to the builder

- Module layout (for example `tui/`, `summary.py`), Textual widgets, colours apart from those
  fixed above (red REC and logo, green You, blue Them), and the refresh rate (the state file
  updates every 0.5 s).
- The exact keymap beyond the keys listed, plus `q` to quit the TUI (quitting while recording
  asks for confirmation and makes clear the recording continues).
- What to do when the transcript doesn't fit the context, within the rule above.
- The `m` "mute marker" from the mockup: leave it out.

## Appendix: prompt (tested)

The calendar line is built from the meeting date: `strftime("%a %d %b")` for day 0 to 21.

```
Below is the transcript of a meeting. "You" is the person who recorded it; "Them" is everyone else on the call (several people). The speech-to-text is imperfect: expect garbled words and mixed English/French.

Write meeting notes in English, in Markdown, with these sections:
## Summary (3-5 sentences)
## Decisions
## Action items (who, what, deadline if stated)
## Dates and deadlines
## Open questions

Rules: only include what was actually said; if unsure, leave it out. End every bullet with the timestamp it comes from, like [00:12:34].

The meeting took place on Thursday 05 November 2026. When people say a weekday or 'next week', convert it with this calendar, and write dates as 'Fri 13 Nov': Thu 05 Nov, Fri 06 Nov, …, Thu 26 Nov.

TRANSCRIPT:
<transcript.md>
```
