# Compatibility policy

## Versions

Semantic versioning. In a 1.x release:

- MCP tool names and existing parameters are not removed or renamed. New optional parameters may appear.
- Operation names used by `run_operation` stay; renames keep an alias.
- Cached results may be recomputed after an upgrade. Projects, memory and styles are migrated, never discarded.

A change that breaks any of these waits for 2.0.

## What has been verified for 1.1.0

| | Status |
|---|---|
| CachyOS (Arch), Python 3.13, FFmpeg 9.1, i5-10300H + GTX 1650 | tested locally |
| Clean wheel install, `omnivision demo` with networking disabled | tested locally |
| STDIO and local HTTP transport | automated tests |
| Ubuntu (GitHub Actions) | workflow written, **not yet run** |
| Python 3.12 or older | not supported (`requires-python >= 3.13`) |
| macOS, Windows | not supported: the code uses `fcntl`, `/proc` and Linux process groups |
| Claude Code client | tested |
| Codex, Claude Desktop | protocol only, not exercised inside the application |
