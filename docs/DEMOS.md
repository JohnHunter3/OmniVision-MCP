# Reproducible demos

Run on CachyOS, i5-10300H. Everything uses synthetic media: no footage, no GPU, no paid service. Start with `omnivision demo`,
which creates the six-second clip used below (`~/.local/share/omnivision/exports/demo/flight.mp4`) and checks the result itself.

```bash
omnivision demo
CLIP=~/.local/share/omnivision/exports/demo/flight.mp4
```

Then run all eight: `bash examples/demos.sh` (also needs `espeak-ng`, and `whisper-cli` with a model for speech).

| # | Demo | Command | Expected | Obtained on 2026-12-29 | Limitations |
|---|---|---|---|---|---|
| 1 | Find text in a video | `omnivision search "$CLIP" "GATE 07"` | one hit after 2 s | 1 hit, 2.875–3.833 s, confidence 1.0 | time precision is the sampling interval, not the frame |
| 2 | Find speech by timestamp | `omnivision transcribe say.wav --language en` | two sentences around a 2 s pause | 0.00–2.24 s "Flight 42 is now boarding." and 4.68–6.32 s "Please go to gate 7." | synthetic voice; numbers come out as digits |
| 3 | Extract frames | `omnivision frames "$CLIP" --time 1 --time 3` | two JPEGs | frames at 1.0 s and 3.0 s in the cache | |
| 4 | Subtitles | `omnivision transcribe say.wav --export srt` | SRT with two cues | 2 cues | check the text before publishing |
| 5 | Detect cuts | `omnivision run detect_scenes '{"path": "..."}'` | cuts at 2 and 4 s | 2.0 s and 4.0 s | hard cuts; gradual transitions are harder |
| 6 | Analyze audio | `omnivision audio say.wav` | loudness, peak, pause | -20.1 LUFS, true peak -2.1 dBTP, silence reported | |
| 7 | Compare videos | `omnivision compare flight.mp4 small.mp4` | same content, lower resolution | 640x360 vs 320x180, shots matched at 0, 2 and 4 s | the sharpness score is not comparable across resolutions |
| 8 | Simple edit | `omnivision run remove_silence '{"path": "talk.mp4"}'` | pause removed, source untouched | timeline with 0–2.38 s and 4.62–6.48 s | returns an editable timeline; rendering is a separate step |

Demos 1, 3, 5, 6 and 7 need no speech model and no GPU.

The longer walk-through with a saved JSON output is [`examples/flight-board.sh`](../examples/flight-board.sh).
