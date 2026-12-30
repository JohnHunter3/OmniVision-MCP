# Compatibility policy

## Versions

Semantic versioning. Within a major release:

- MCP tool names and existing parameters are not removed or renamed. New optional parameters may appear.
- Operation names used by `run_operation` stay; renames keep an alias.
- Cached results may be recomputed after an upgrade. Projects, memory and styles are migrated, never discarded.

A change that breaks any of these waits for the next major release. Going from 1.x to 5.0 breaks none of them: 2.0, 3.0 and
4.0 were internal milestones.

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
