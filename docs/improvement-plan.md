# Improvement plan

**Status (2026-11-05, evening):** sections 0, 2, 3 and the small items in 6 are
**done**; section 1 is partly done (the CPU keeps fragment packing, the GPU skips it); 4 and 5 are open.
The GPU result on the first call: 20:48 of audio in 1:14, against 13:30 on the CPU (11×, below the
15× target). Words and French passages match the CPU transcript. Most of the time goes into the
encoder (each utterance is padded to a 30 s window); greedy decoding saved only 16 s and
was less accurate, so beam search stays. Next lever: shorter encoder context (`audio_ctx`)
for short utterances, after checking accuracy.

Ordered roughly by value. Findings from the first real meeting (2026-11-05,
20 min Teams call in the browser) are marked **[first call]**.

## 0. Run transcription on the GPU (required for the next call)  **[first call]**

**Requirement (user, 2026-11-05):** the next meeting must be transcribed on the
RX 9070, not the CPU. Target: a 1-hour call in under 3 minutes.

**Chosen route: whisper.cpp + Vulkan**, driven per utterance from Python.
- It's already built at `~/.local/src/whisper.cpp` (with `-DGGML_VULKAN=ON`), and the
  `large-v3-turbo` ggml model and Silero VAD model are downloaded there.
- Tested on this machine: it uses the RX 9070 (RADV GFX1201) and is far faster than the CPU.
- Its one flaw in testing was detecting the language only once per file, which then
  translated French into English. That goes away if we keep our own utterance
  splitting and send each utterance separately:
  - Run a long-lived `whisper-server` (model stays loaded on the GPU), started by `meet`
    when transcription begins and stopped afterwards.
  - Per utterance, POST to `/inference` with `language=auto` and `response_format=verbose_json`.
    If the detected language isn't in `--langs`, resend with the likeliest allowed one
    (the previous utterance's language).
  - Keep the existing repair pass (re-send skipped tails) and hallucination filters.
- Fall back to the current CPU path automatically if the server or Vulkan is missing,
  with a clear message in the terminal.
- Make the build reproducible: a `scripts/build-whisper-vulkan.sh` that fetches
  Vulkan-Headers and SPIRV-Headers into a local prefix (no sudo), as done by hand on 2026-11-05.

**Rejected for now: faster-whisper on ROCm.** CTranslate2 has no official ROCm
wheels; community builds exist for RDNA3/3.5 but none verified for RDNA4 (gfx1201).
It would also need a ROCm install (sudo). Revisit if official wheels appear.

**Acceptance:** re-transcribe the 2026-11-05 recording on the GPU, then compare it
with the CPU transcript. It must be at least 15× faster, with no French translated
into English and no dropped passages.

## 1. Transcription speed on CPU (fallback path)  **[first call]**

**Problem.** The mic track ran at ~1.2× real time, not the ~4× measured in testing,
so 20 minutes of call took far longer to transcribe than expected. The likely
cause: the audio is split at every 0.4 s pause, and every piece, however short,
costs a full 30 s Whisper encoder pass. A choppy track (the webcam mic picks up
room sound and short interjections) yields hundreds of tiny pieces.

**Plan.**
- **Pack short utterances.** Group consecutive utterances into one window of up to ~25 s
  when the language is likely to be the same. Run language detection once per group,
  then split the group only if the detected languages disagree. This brings the
  encoder cost back close to one pass per 30 s of speech.
- **Measure before and after** on the real 2026-11-05 recording (keep it as a
  benchmark fixture locally, not in git): utterance count, × real time, and a
  spot-check that French and English are still not translated.
- **Batch encoding.** faster-whisper's `BatchedInferencePipeline` can encode several
  windows at once on the CPU.
- Utterance packing helps the GPU path too (fewer requests), so build it once
  and share it between both paths.
- **Show an ETA** (remaining speech ÷ current rate) instead of only a percentage.

## 2. Device selection  **[first call]**

The recorder used the system defaults (Brio webcam mic and Protocol Max IEMs)
while the user wears a headset, so the mic track carried room sound and was choppy.

- Warn at start when the default mic is a webcam and a headset mic is present.
- Allow a remembered default via `MEET_MIC` / `MEET_OUTPUT`, or a config file.
- Optionally follow the device the call app actually uses, via PipeWire stream
  inspection (`pw-dump`) for the Teams/Zoom/browser playback stream.

## 3. Start/stop ergonomics  **[first call]**

- `meet stop` to finish a recording running elsewhere: write a PID file in the
  meeting folder, then send SIGINT. Today it takes `pkill -INT -f ...`, and that
  pattern can match the shell that runs it.
- `meet status` to show the live REC line of a background recording.
- A tray or status-bar indicator (e.g. a niri/waybar module), so the REC state
  is visible without a terminal.

## 4. Speaker separation for "Them"

Everyone on the remote side is currently "Them". Add local diarization
(e.g. pyannote or a lighter embedding + clustering approach) on `them.flac`, giving
"Speaker 1/2/…" labels that can be renamed afterwards.

## 5. Video

Screen capture through the xdg-desktop-portal ScreenCast (niri supports it)
→ PipeWire → ffmpeg with VAAPI H.264/AV1 encode, muxed with the two audio tracks.
Keep the audio-first design: video is optional and must never put the audio
recording at risk (run it as a separate process).

## 6. Smaller items

- Language label per paragraph is approximate when a paragraph spans a switch.
- "I don't know."-style one-line hallucinations still slip through occasionally;
  consider dropping very short segments with low `avg_logprob`.
- Notifications fail when `LD_LIBRARY_PATH` points at another app's libnotify;
  already worked around by stripping it, revisit if notifications go missing.
