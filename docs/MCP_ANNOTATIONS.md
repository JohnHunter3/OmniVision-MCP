# MCP tool annotations

Every tool publishes `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint` as explicit booleans
(`tests/test_annotations.py` checks them over a real STDIO session).

Annotations are hints for the client. They are **not** a security control: path rules, output folders and process
limits are enforced by the server whatever the hints say (see [SECURITY.md](SECURITY.md)).

## Criteria

- **Read-only**: the tool creates nothing the user keeps and changes no user data or preference. Filling the derived
  cache (`~/.cache/omnivision`, safe to delete, rebuilt on demand) and writing the local log do not count.
- **Destructive**: the tool can delete or replace something that existed before the call.
- **Idempotent**: repeating the call with the same arguments has no further effect.
- **Open world**: the tool talks to external systems. Only `run_operation` and `jobs` can: they reach local extensions the user enabled, which are not sandboxed and may use the network. No other tool does. The optional Ollama integration only accepts a
  loopback address. Model downloads happen only in the `omnivision models install` CLI command, never from a tool.

## Matrix

| Tool | readOnly | destructive | idempotent | openWorld | Why |
|---|---|---|---|---|---|
| `analyze_video` | true | false | true | false | Writes only cached results and the contact sheet |
| `get_metadata` | true | false | true | false | ffprobe |
| `extract_frames` | true | false | true | false | Frames go to the cache |
| `get_timeline` | true | false | true | false | Reads a cached analysis (runs it if missing) |
| `search_video` | true | false | true | false | Same |
| `inspect_moment` | true | false | true | false | Same |
| `analyze_audio` | true | false | true | false | Spectrogram and waveform images go to the cache |
| `compare_videos` | true | false | true | false | Cached analyses |
| `list_operations` | true | false | true | false | Introspection |
| `get_capabilities` | true | false | true | false | Reads program and model availability |
| `transcribe` | false | false | true | false | Only `export` creates a file. Repeating it writes nothing; a file that differs (edited) is kept and a new name is used; creation is exclusive |
| `produce_video` | false | false | false | false | Creates a new project and renders; never overwrites |
| `run_operation` | false | true | false | false | Reaches every operation, including delete, reset, restore and cache cleaning. Classified by the worst case |
| `creative_memory` | false | true | false | false | `forget` deletes memories; `feedback` and `learn` add new records each time |
| `jobs` | false | true | false | false | `cancel` stops running work; `resume` runs it again |

`run_operation`, `creative_memory` and `jobs` mix reads and writes. Splitting them would change the public tool list,
so they keep one name each with the conservative classification.
