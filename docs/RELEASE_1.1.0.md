# OmniVision MCP 1.1.0 — release candidate report (2026-12-29)

Branch `feat/v1.1.0` was pushed for review in [PR #1](https://github.com/JohnHunter3/OmniVision-MCP/pull/1). Status below refers to commit `d38b268`.

## Summary

Security, trust, installation and quality release. No tool or operation removed or renamed; no new features beyond `demo` and
one catalogued model. 174 tests pass on the reference machine. [CI](https://github.com/JohnHunter3/OmniVision-MCP/actions/runs/52573476226) and [Security](https://github.com/JohnHunter3/OmniVision-MCP/actions/runs/52573476756) passed. The on-demand full suite is separate.

## Initial diagnosis (1.0.0)

| Priority | Finding |
|---|---|
| High | No MCP annotations on any of the 15 tools |
| High | OCR downloaded a model during the first tool call |
| Medium | Demucs would download its weights during the first tool call (found by independent review) |
| Medium | `ollama_url` checked by text prefix; proxy variables could reroute the local call |
| Medium | Cache limit never applied unless asked |
| Low | Temporary file left on failed atomic write; `worker.log` unbounded; subtitle re-export overwrote edits |
| Low | Models pinned only on first download; no CI, lint or type check; one order-dependent test |

All fixed. Details in [CHANGELOG.md](../CHANGELOG.md). Annotation matrix: [MCP_ANNOTATIONS.md](MCP_ANNOTATIONS.md).

## Test results

| Check | Result |
|---|---|
| Baseline, 1.0.0 | 160 passed, 1 failed (order-dependent test) |
| Full suite, 1.1.0 | 174 passed |
| `ruff check`, `mypy` (6 modules) | clean |
| `twine check` on wheel and sdist | passed |
| Clean wheel install, `demo` with networking disabled | passed |
| `pip-audit` | 1 advisory, `pillow` 13.0.0 CVE-2026-137940, no fixed release; affects `ImageMath`, not used here |
| Independent review of the diff | 4 defects, all fixed |

Benchmarks before and after: [BENCHMARKS.md](BENCHMARKS.md) (no performance change). Demos: [DEMOS.md](DEMOS.md).
Compatibility: [COMPATIBILITY.md](COMPATIBILITY.md). Installation: [README](../README.md#install-as-a-package).

## Technical pending items

- Heavy dependencies are not split into optional extras; `requires-python` stays at 3.13.
- mypy covers 6 of the modules.
- The SONORA subprocess does not react to client cancellation until it ends.
- The automatic cache trim is LRU over regenerable data; it was not tested against a multi-gigabyte cache.
- Messages and tool descriptions are still in Portuguese.
- The full suite was not run with models absent.

## External pending items (need the maintainer's authorization)

Merge, release, PyPI publication, MCP Registry and directory submissions
([DISTRIBUTION.md](DISTRIBUTION.md)), enabling private vulnerability reporting, filing the
[contribution ideas](community/CONTRIBUTION_IDEAS.md), a new M8ven assessment.

## Release verification (2026-12-29, commit d38b268 plus documentation-only commits)

| Check | Result |
|---|---|
| CI and Security on GitHub | passed at `d38b268` |
| `tools/list` from the installed command, STDIO | 15 tools, 60 booleans; about 0.9 s |
| Annotation and STDIO tests, native | 4 passed; the annotation test takes 1.8 s. A 60 s timeout seen in the reviewer's sandbox did not reproduce |
| Claude Code (`claude mcp list`) | connected |
| Side effects of 14 tools plus one `run_operation` call, offline, each called twice | only `transcribe` with `export` created a file; the repeat created nothing. `produce_video` was not exercised |
| Wheel and sdist in clean environments, offline | both executables, `demo` and STDIO passed |
| `uvx --from <wheel> omnivision-mcp --version` | passed; `uvx omnivision-mcp` needs the PyPI package |
| Full analysis content, 1.0.0 against 1.1.0, two synthetic clips | texts, speech, scenes, events and timestamps identical; only timing figures differ |

**Verdict: ready to merge.** No blocker found in the candidate. Before publishing to PyPI: merge, tag, configure trusted publishing.
The accepted Pillow advisory ([SECURITY.md](../SECURITY.md)) means the dependency audit is not clean without reservation.

## Proposed release notes

**v1.1.0 — security, installation and quality.** All 15 MCP tools now declare their annotations. No tool downloads anything
during use. `omnivision demo` checks an installation end to end, offline. Installable with `uv tool` or `pipx`.

## Files for independent review

`git diff origin/main...feat/v1.1.0`. Look first at `src/omnivision/server.py`, `core.py`, `jobs.py`, `models.py`, `ocr.py`,
`audio.py`, `vision.py`, `demo.py`, `cli.py`, `.github/workflows/`.

## Recommended next steps

1. Review PR #1 and confirm all required checks pass on its latest commit.
2. Merge, tag `v1.1.0`, then publish to PyPI.
3. Submit `server.json` to the MCP Registry after the package is on PyPI.
