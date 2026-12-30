# OmniVision Unified

**OmniVision Unified** is one product: one install, one MCP server, one diagnosis. Package, command and tool names stay `omnivision`.

<!-- mcp-name: io.github.JohnHunter3/omnivision-mcp -->

[![M8ven Verified Publisher](https://m8ven.ai/badge/mcp/johnhunter3-omnivision-mcp-ms8hf6?v=af395b5dfec38e69a577157bf806c3ff&variant=verified)](https://m8ven.ai/mcp/johnhunter3-omnivision-mcp-ms8hf6?s=readme)

**Search a video by what appears on screen, jump to the frame and turn a clip into a captioned edit.** OmniVision runs media tools on Linux. Use the command line on its own or connect an AI assistant through the Model Context Protocol (MCP).

**English** · [Português do Brasil](README.pt-BR.md) · [Try the demo](#try-the-demo) · [Connect an assistant](#connect-an-assistant) · [Contribute](CONTRIBUTING.md) · [MIT](LICENSE)

![Flight board demo. Three scenes start at 0, 2 and 4 seconds. OCR finds FLIGHT 42, GATE 07 and BOARDING.](docs/assets/flight-timeline.gif)

**When does the gate number appear?** The scene changes at 2.000 s. The first sampled frame where OCR reads `GATE 07` is at 2.875 s. That distinction matters when trimming a clip. Use the match to locate the scene, then inspect nearby frames to pick the cut.

[Demo script](examples/flight-board.sh) · [Actual JSON output](examples/flight-board.json) · [Release v5.0.0](https://github.com/JohnHunter3/OmniVision-MCP/releases/tag/v5.0.0)

## Try the demo

You need **Linux**, Git, [uv](https://docs.astral.sh/uv/), FFmpeg with `ffprobe` and the `drawtext` filter, and a font such as DejaVu Sans. The installer uses Python 3.13. Install `whisper-cli` from whisper.cpp for speech transcription. The demo is silent and needs no API key or GPU.

Run these commands from a directory where you want to keep the checkout. This installs the CLI in a virtual environment, links it at `~/.local/bin/omnivision` and skips client registration and the optional model catalog. Package installation needs a network connection.

```bash
git clone https://github.com/JohnHunter3/OmniVision-MCP.git
cd OmniVision-MCP
./scripts/install.sh --no-clients --no-models
export PATH="$HOME/.local/bin:$PATH"
bash examples/flight-board.sh
```

The installer ends with `doctor`. It reports `FALTA` and exits with code 1 if `whisper-cli` is missing. If that is the only missing requirement, you can still run the silent demo.

The script creates a six-second clip in a fresh folder under `/tmp` and prints its path. Look for **3 scenes**, **2 cuts** and **3 lines of text** in the JSON. OCR times may vary. Some diagnostics and event labels are in Portuguese.

## Install as a package

The package is **not on PyPI yet**. Until it is, install from the repository with either tool, then check the result:

```bash
uv tool install git+https://github.com/JohnHunter3/OmniVision-MCP
```

```bash
pipx install git+https://github.com/JohnHunter3/OmniVision-MCP
```

```bash
omnivision doctor
```

```bash
omnivision demo
```

This needs Python 3.13, `ffmpeg` and `ffprobe`. Models are a separate, explicit download (`omnivision models install all`, about
0.9 GB). Upgrade with `uv tool upgrade omnivision-mcp` or `pipx upgrade omnivision-mcp`; remove with `uv tool uninstall` or
`pipx uninstall`. Data stays in `~/.local/share/omnivision` and `~/.cache/omnivision`.

## One install, one diagnosis

```bash
omnivision setup
```

It lists each function with its state, the reason and the next step, shows the models still missing with their size and your
free disk, and downloads only after you agree (`--yes` in scripts). Running it again fetches only what is missing. Genres and
MIDI composition work on any machine; full production also needs SONORA and REAPER ([what needs what](docs/MUSIC.md)).

## Offline, downloads and files

| | |
|---|---|
| Works offline | Everything, after packages and models are installed. `omnivision demo` passes with networking disabled |
| Needs a download | Python packages; models, only with `omnivision models install`; Demucs, only if you ask for it |
| Writes files | Cache in `~/.cache/omnivision`; exports, models and database in `~/.local/share/omnivision`; projects in `~/OmniVision-Studio`. Inputs are never modified |
| Experimental | Speaker separation, camera motion, facial expression, beat/key/chord estimates, DaVinci delivery (not validated inside Resolve) |

[Demos](docs/DEMOS.md) · [Compatibility](docs/COMPATIBILITY.md) · [Tool annotations](docs/MCP_ANNOTATIONS.md)

## Connect an assistant

For the full model catalog (about 0.9 GB, excluding Demucs), run `./scripts/download_models.sh`. To register just one client, choose its command below and restart that client.

```bash
# Claude Code
claude mcp add --scope user omnivision -- "$HOME/.local/bin/omnivision" serve

# Codex
codex mcp add omnivision -- "$HOME/.local/bin/omnivision" serve
```

For Claude Desktop, see the [manual JSON configuration](docs/MCP_CLIENTS.md). Running `./scripts/setup_clients.sh` instead configures supported clients together, backs up settings and installs skills. In v1.0.0, Claude Code connected successfully. Codex and Claude Desktop passed protocol checks, with in-app validation still pending.

| Ask your assistant | What to expect |
| --- | --- |
| “Find GATE 07 in this file and show me the matching frame.” | `search_video` locates the text and `inspect_moment` retrieves nearby frames. |
| “Transcribe this interview and export SRT subtitles.” | `transcribe` uses whisper.cpp and a local speech model. |
| “Make three 30-second clips from this podcast.” | The `repurpose` operation creates separate editing projects. |
| “What can I run on this machine?” | `get_capabilities` reports available tools and missing integrations. |

**Privacy.** Media processing runs locally. A connected client may send returned frames, text, transcripts and metadata to its provider. Use the CLI alone to keep results out of a cloud assistant. By default, inputs can come from your home directory and `/tmp`, with exclusions. [Narrow file access](docs/CONFIGURATION.md) before connecting a client if needed.

## Work from the terminal

Replace the example paths with your own files. Projects normally live under `~/OmniVision-Studio/Projects/`.

```bash
omnivision analyze video.mp4 --mode standard
omnivision search video.mp4 "GATE 07"
omnivision transcribe interview.mp4 --export srt
omnivision ops edit
omnivision jobs list
omnivision dashboard
```

Blender, Krita, Inkscape, Natron, Remotion and REAPER with SONORA are optional integrations. Run `omnivision capabilities --test` to exercise the tools on your machine.

## New in 5.0.0

These arrived after v1.0.0. The [changelog](CHANGELOG.md) has the full list.

- **Search by question.** `search_video` takes natural-language queries, including "after X" and "before X", with a time range and pages.
- **Picture and sound sync.** `measure_av_sync` reports offset and drift. It needs flash-and-beep or clap markers.
- **MIDI preview.** `preview_midi` renders a plain technical WAV, with optional stems, without a studio. It is not a production mix.
- **Portable project.** The `pacote` export format writes a Kdenlive project with copies of its media and relative paths, so you can move the folder.
- **Safer speech cuts.** Phrases that differ in a negation, price or condition are kept (Portuguese word lists). Reframing uses blurred margins when a crop would hide faces, product or on-screen text.
- **Tracking and memory.** `track_objects` swaps identities less often when subjects cross and says when `max_frames` stopped it. A project exception no longer leaks into your general preferences.
- **Model downloads.** An interrupted download resumes when the server confirms the same file, and is refused up front if disk space is short.
- **Finding and cutting.** `search_content` searches indexed sources with timestamps. `find_highlights` proposes highlights from recorded files. The dashboard trims cuts, fixes captions and restores versions.
- **Checked prices.** In campaigns, OmniVision tells price, instalment, down payment, discount and previous price apart in recorded Portuguese speech, shows the phrase and asks when in doubt. In 200 unseen phrases it was right in 88%, so check every price before you publish.
- **Creating.** Briefs take required, forbidden and preserved content. Also new: comparable music versions, `motion_sequence`, optional local generators, campaigns, English and Spanish versions from translations you supply, and audio restoration.
- **Sharing and extending.** A portable review package, local metrics import and declarative extensions. Extensions are **not sandboxed**: enable only code you have read. See [Privacy](docs/PRIVACY.md) and [Security](docs/SECURITY.md) (in Portuguese).

```bash
omnivision run measure_av_sync '{"path": "clap.mp4"}'
omnivision run preview_midi '{"midi": "idea.mid", "stems": true}'
omnivision run export_project '{"project": "my-project", "formats": ["pacote"]}'
```

The new measurements use synthetic media only. Human speech, real footage and people have not been measured. Some fast tempos are still reported at half speed (136 and 156 BPM in the unseen set) and some syncopated slow ones doubled (67 and 88 BPM); check `alternative` and `ambiguous`. A short dissolve out of a panning shot can be missed. See [Limitations](docs/LIMITATIONS.md) (in Portuguese).

## Performance and limits

On one **20-second, 1080 × 1920** video in standard mode, v1.0.0 took **20.8 s** on the first pass and **0.4 s** with a warm cache. Peak RAM was **547 MB** on CachyOS with an i5-10300H, a GTX 1650 (4 GB) and 16 GB RAM. This is a separate [benchmark](docs/BENCHMARKS.md) from the flight demo.

The [v1.0.0 test report](TEST_RESULTS.md) records 161 passing tests and 12 end-to-end scenarios. Speech was evaluated on synthetic voices. Speaker separation and camera motion are estimates. OmniVision does not clone voices or generate video from text.

## Help improve OmniVision

Try the flight demo on a different Linux distribution. If the text or cuts differ, [report what changed](https://github.com/JohnHunter3/OmniVision-MCP/issues/new/choose) with your FFmpeg version and the relevant JSON fields. Contributions in English and Portuguese are welcome. [Contributor guide](CONTRIBUTING.md)

### Reference guides in Portuguese

- **Getting started** · [Installation](docs/INSTALLATION.md) · [MCP clients](docs/MCP_CLIENTS.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)
- **Workflows** · [Recipes](docs/WORKFLOWS.md) · [15 MCP tools](docs/MCP_TOOLS.md) · [Creative memory](docs/CREATIVE_MEMORY.md) · [Integrations](docs/INTEGRATIONS.md)
- **System** · [Configuration](docs/CONFIGURATION.md) · [Performance](docs/PERFORMANCE.md) · [Models](docs/MODEL_CATALOG.md) · [Plugins](docs/PLUGIN_CATALOG.md)
- **Trust** · [Privacy](docs/PRIVACY.md) · [Security](docs/SECURITY.md) · [Third-party licenses](docs/THIRD_PARTY_LICENSES.md) · [Limitations](docs/LIMITATIONS.md)
- **Development** · [Development guide](docs/DEVELOPMENT.md) · [Architecture](docs/ARCHITECTURE.md) · [Changelog](CHANGELOG.md) · [Roadmap](ROADMAP.md) · [Decisions](DECISIONS.md) · [Tasks](TASKS.md)
