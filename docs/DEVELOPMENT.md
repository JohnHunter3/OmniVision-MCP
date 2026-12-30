# Development

```bash
git clone https://github.com/JohnHunter3/OmniVision-MCP.git && cd OmniVision-MCP
uv venv --python 3.13 && uv pip install -e ".[dev]"
```

System packages for the tests: `ffmpeg`, `espeak-ng`, DejaVu fonts. Tests whose models or desktop programs are missing are skipped.

| Check | Command | When |
|---|---|---|
| Lint | `ruff check src tests benchmarks scripts` | every change |
| Types | `mypy` (only the modules listed in `pyproject.toml`) | every change |
| Fast tests | `pytest -q tests/test_annotations.py tests/test_security.py` | every change |
| Full suite | `pytest -q -n 4` (about 5 minutes on the reference machine) | before a pull request |
| Packages | `python -m build` | release |
| Benchmarks | `python benchmarks/benchmark.py` ([BENCHMARKS.md](BENCHMARKS.md)) | performance changes |

## Adding a tool or operation

Prefer an operation in `ops.py` to a new MCP tool: the tool list costs context in every conversation. A new tool needs its four
annotations in `server.py`, a row in [MCP_ANNOTATIONS.md](MCP_ANNOTATIONS.md) and in `tests/test_annotations.py`.

## Review checklist

- A test fails without the change and passes with it.
- No shell, no new network call, nothing overwritten outside OmniVision folders.
- Heavy imports stay inside the function that needs them.
- Documentation states only what was run.

## Conventions

Match the surrounding code: short functions, Portuguese docstrings and user messages, lines up to 200 columns.
