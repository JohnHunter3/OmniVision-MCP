# Music: what needs what

One install. Each operation states its own requirements: `omnivision capabilities --details`, or `get_capabilities(details=true)`.

| Operation | Needs | Without it |
|---|---|---|
| `analyze_music`, `analyze_music_detail`, `melody_to_midi`, `analyze_mix`, `analyze_mastering` | FFmpeg, librosa (installed with OmniVision) | — |
| `detect_instruments` | FFmpeg, `audio-tagger` model | `omnivision models install audio-tagger` |
| `export_reaper` | FFmpeg, librosa | writes files to open later; REAPER is not needed |
| `preview_midi` | nothing extra | technical WAV preview with simple synthesis, not a production sound |
| `list_genres`, `genre_profile`, `generate_midi` | nothing extra | with SONORA its theory, style profiles and extra genres are used |
| `search_instruments`, `plugin_catalog`, `critique_music` | SONORA | unavailable, with the reason |
| `create_music_project`, `mix_music`, `master_music`, `inspect_reaper`, `render_reaper`, `export_music_midi` | SONORA and REAPER | unavailable, with the reason |

Statuses: `unavailable` (a component is missing), `available` (present, not tested), `working` (tested here with these paths and
versions), `failed` (tested and failed). `omnivision capabilities --test` runs the tests. A result stops counting when the
version, the program or the studio path changes.

## Without SONORA

`generate_midi` composes with OmniVision's own theory module and says so (`"engine": "omnivision"`): 18 genre recipes,
repeatable by seed, one MIDI track per role. It is **not** the same music SONORA would write for that seed (different voicing
and humanisation), and there are no style profiles, instrument choice, sound or mix. Nobody has judged it by ear yet.

## Three different things

| You get | From | Sound? |
|---|---|---|
| MIDI file (notes, one track per role) | `generate_midi`, on any machine | no |
| Rendered audio and `.rpp` project | `create_music_project`, `render_reaper` with SONORA and REAPER | yes |
| Files to open later in REAPER (markers, tempo, MIDI from an analysed song) | `export_reaper`, on any machine | no; REAPER is not controlled |

A studio answer counts only if it matches the contract of the action and every file it names exists. Otherwise it is an error,
portable functions answer with OmniVision's composer and say so, and nothing that writes is retried.

## Why SONORA is still external

SONORA and the `Music/Production` studio have no licence and no public source, so they are not distributed with OmniVision.
They also read `~/Music/Production` directly: `music_studio_dir` does not move them, and the diagnosis warns when you set it.
REAPER is commercial software installed by you.

## Configuration

`sonora_dir` (or `OMNIVISION_SONORA_DIR`) points to the folder with the `sonora` launcher.
