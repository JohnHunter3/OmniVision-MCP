# Contribution opportunities

Proposals for issues, not yet filed. Each one comes from a gap visible in the code or the documentation.

## 1. Translate CLI and doctor messages to English

- **Why:** User-facing messages are Portuguese only, which blocks most first-time users.
- **Files:** src/omnivision/cli.py, core.py
- **Difficulty:** Medium
- **Done when:** A language setting (default unchanged) switches CLI and doctor output to English; tests cover both.
- **Labels:** enhancement, i18n, help wanted

## 2. Translate MCP tool descriptions to English

- **Why:** Assistants read English descriptions more reliably and international reviewers can audit them.
- **Files:** src/omnivision/server.py, docs/MCP_TOOLS.md
- **Difficulty:** Easy
- **Done when:** All 15 descriptions and the server instructions in English; schema size not larger than 110% of today.
- **Labels:** i18n, good first issue

## 3. Verify installation on Ubuntu LTS

- **Why:** Only CachyOS has been exercised.
- **Files:** docs/COMPATIBILITY.md, scripts/install.sh
- **Difficulty:** Easy
- **Done when:** Package install and `omnivision demo` results posted with distribution and FFmpeg versions.
- **Labels:** testing, good first issue

## 4. Verify installation on Fedora

- **Why:** Package names and codecs differ (ffmpeg-free).
- **Files:** docs/COMPATIBILITY.md, docs/TROUBLESHOOTING.md
- **Difficulty:** Easy
- **Done when:** Demo result and any missing codec documented.
- **Labels:** testing, good first issue

## 5. Distribution-aware fix hints in doctor

- **Why:** Hints show Arch and Debian commands only.
- **Files:** src/omnivision/cli.py
- **Difficulty:** Easy
- **Done when:** doctor reads /etc/os-release and prints the matching command; unit test with sample files.
- **Labels:** enhancement, good first issue

## 6. Lazy loading of heavy dependencies

- **Why:** The product ships as one install; features that are not used should not cost memory or start-up time.
- **Files:** server.py, analyze.py, audio.py, ocr.py
- **Difficulty:** Medium
- **Done when:** A measurement shows which imports happen at server start and in a metadata call; unneeded ones are deferred; no feature changes.
- **Labels:** performance

## 7. Type-check more modules

- **Why:** mypy covers six modules; the rest report errors.
- **Files:** pyproject.toml, src/omnivision/*.py
- **Difficulty:** Easy
- **Done when:** One more module added to `tool.mypy.files` with zero errors. One module per pull request.
- **Labels:** typing, good first issue

## 8. Cancel SONORA subprocess trees

- **Why:** music_studio uses subprocess.run with a timeout: client cancellation is not noticed until it ends.
- **Files:** src/omnivision/music_studio.py
- **Difficulty:** Medium
- **Done when:** Cancellation stops the bridge process within a second without killing a REAPER the user opened; test with a fake bridge.
- **Labels:** bug, help wanted

## 9. Progress and pagination for long search results

- **Why:** search_video returns every match.
- **Files:** src/omnivision/analyze.py, server.py
- **Difficulty:** Easy
- **Done when:** Optional page argument; default output unchanged for short results.
- **Labels:** enhancement, good first issue

## 10. Measure NVENC and CPU rendering on other GPUs

- **Why:** All timings come from one GTX 1650.
- **Files:** docs/BENCHMARKS.md
- **Difficulty:** Easy
- **Done when:** benchmarks/benchmark.py JSON and GPU model added to the documentation.
- **Labels:** performance, help wanted

## 11. Evaluate transcription with recorded human speech

- **Why:** Accuracy was measured on synthetic voices only.
- **Files:** scripts/validate.py, TEST_RESULTS.md
- **Difficulty:** Medium
- **Done when:** Word error rate on openly licensed Portuguese and English speech, with sources.
- **Labels:** testing, help wanted

## 12. Public accuracy benchmark for cut detection

- **Why:** No measurement on a public set.
- **Files:** benchmarks/, src/omnivision/video.py
- **Difficulty:** Medium
- **Done when:** Script that downloads an openly licensed annotated set and reports precision and recall.
- **Labels:** testing

## 13. Validate client setup inside Codex and Claude Desktop

- **Why:** Only the protocol was checked.
- **Files:** docs/MCP_CLIENTS.md
- **Difficulty:** Easy
- **Done when:** Screenshots or logs of one tool call in each application, with versions.
- **Labels:** integrations, testing

## 14. Document and test other MCP clients

- **Why:** Cursor, Zed, Continue and others are unverified.
- **Files:** configs/, docs/MCP_CLIENTS.md
- **Difficulty:** Easy
- **Done when:** One verified configuration example per pull request.
- **Labels:** integrations, good first issue

## 15. Podcast chapter export

- **Why:** Transcripts exist but there is no chapters file format.
- **Files:** src/omnivision/transcribe.py, integrations.py
- **Difficulty:** Medium
- **Done when:** export_edit writes YouTube chapter text and Podcasting 2.0 JSON with tests.
- **Labels:** enhancement
