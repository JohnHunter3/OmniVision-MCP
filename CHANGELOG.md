# Changelog

## 5.0.0 — 2026-12-30, OmniVision Unified

First stable release since 1.0.0. It brings together everything listed under 5.0.0rc1 to rc4 and the earlier unreleased versions
below; the code is the one of rc4. The 15 MCP tools are the same as in 1.0.0.

Known limits, measured and accepted for this release:

- The price check in speech is a heuristic. On 200 sealed phrases it was right in 176, accepted 8 of 97 values that were not the
  price and asked for 16 of 103 needless reviews. No piece is approved without a person.
- Nobody has scored the voices by ear yet, and tests use synthetic media. Real footage, a second physical machine and the
  Kdenlive, Shotcut and DaVinci Resolve windows have not been checked.
- Linux only.

## 5.0.0rc4 — release candidate, OmniVision Unified

Answers the audit of rc3. Still not a stable release: human listening, real footage and a second physical machine have not
been checked.

- Prices in speech: the whole sentence and its neighbours now count, not only the words next to the value. New roles: recurring
  charge of any period ("a cada quinze dias"), fee, part of the product, estimate, another option, and amounts that are not
  prices. Coupons, sign-ups, subscribers, referrals, second units and competitors are caught when said further away.
- A qualifier glued to the value that the reader does not know ("R$ 40 no plano ouro", "R$ 90 pra moto") asks for a review
  instead of passing. Hints of denial away from the value raise a doubt, never a conflict.
- Fewer needless reviews: a clean sentence such as "Terreno de esquina, noventa e cinco mil" is a price now.
- Approvals given in an earlier version stay, with the new doubt listed in `review_notes`.
- On-screen text shown for half a second or less is found in still scenes, and text start times are more precise. Sampling
  used to skip about every other planned frame. Reading now decodes more frames and takes up to about twice as long.
- `analyze_audio` music results say `ambiguous: true` when the tempo could be half or double.
- The dashboard cookie is only valid inside a random path of each run, so another local server does not receive it.
- `define_campaign` refuses `says` given as a list, which used to fail later.
- The optional Demucs setup installs fixed versions.

## 5.0.0rc3 — release candidate, OmniVision Unified

Answers the second independent review. Still not a stable release: human listening, real footage and a second physical
machine have not been checked, and the final audit comes first.

- Campaigns read the role of every price in the recorded speech, in figures or words: price, previous, denied, instalment,
  entry, remainder, monthly, annual, minimum, maximum, discount, unit, conditional, credit or another shop's price. Only a
  price is accepted; anything else asks for a review with the phrase that caused it. "De setenta e nove reais e noventa
  centavos por..." and "Doze parcelas de R$ 49,90" were accepted before.
- `campaign_status` lists `facts`: confirmed, missing, conflicting, ambiguous, unverified or manually confirmed, with the
  evidence. `confirm_fact` records who confirmed what; it expires when the data, media, cut or text changes.
- After a video piece is built, the prices read on screen are compared with the campaign data.
- Narration says ChatGPT, Claude, GitHub, FFmpeg, Kdenlive, Pix, acronyms and versions such as 5.0.0rc3 properly in
  Portuguese. `narrate` accepts `pronunciation`. Captions keep the written text. New narrations with these names sound different.
- The natural voice style keeps each chosen sentence, so repeating or fixing one line does not record the others again.
- Fixed: dissolves in Kdenlive projects did not happen, and colours of untagged sources differed from the render.
- Operations answer a wrong parameter type with what is expected instead of an internal error.
- Security: SVG images embedded in an SVG are refused, review packages have a total JSON limit, every catalogue model has a
  fixed SHA-256, and voice and restoration inputs use the same FFmpeg protocol whitelist as the rest.
- New synthetic benchmarks: `ocr_matrix.py` and `format_matrix.py`.

## 5.0.0rc2 — release candidate, OmniVision Unified

Answers the independent engineering review of rc1. Still not a stable release: human listening, real footage and a second
physical machine have not been checked, and a new independent review comes first.

- Campaigns: recorded speech is checked only inside the selected cut, so a price said elsewhere in the same file no longer
  approves the piece. Spelled-out denials ("não é quarenta e nove reais") and previous prices ("passou de", "era") are
  rejected. An instalment, a "de X por Y" previous price or a number split by the cut asks for a review; `says` confirms it.
- Campaigns: `brand.voice_style="natural"` narrates in the natural style. It has its own cache and fingerprint, so pieces
  already built and approved with the default voice stay valid. The default voice did not change.
- Natural voice style: same chosen takes and identical audio with fewer transcriptions (10 instead of 24 in a six-sentence
  sample; 87.5 s to 71.2 s on the test computer). It is still several times slower than the default.
- Kdenlive projects keep the framing of the render: `cover` and `blur` clips no longer open with black bars.
- On-screen text: a capitalised word no longer comes back with a lowercase first letter ("sÓ HOJE").
- Fixed: transitions failed to render with FFmpeg 7.1 (frame rate not constant at `xfade`).
- `search_video`: partial words are marked in natural-language questions too, and an analysis made in quick mode says that
  speech and on-screen text were not read.
- `compare_versions` says when the installed FFmpeg has no libvmaf instead of leaving the field out.
- Narration reads "R$ 1,5 milhão" as "um vírgula cinco milhão de reais".
- The integrated journey runs from any clone: the 3.0 source it starts from is now in `benchmarks/data`.
- Dashboard: only numbers enter the clip player address (CodeQL `js/xss-through-dom`).

## 5.0.0rc1 — release candidate, OmniVision Unified

2.0, 3.0 and 4.0 were internal development milestones and were never released, so the public version goes from 1.x to 5.0.
Not a stable release: human listening, real footage and a second physical machine have not been checked.

- Fixed: the pt-BR narration voice garbled figures (`R$ 337,30` was spoken as something else); all numbers, money and times
  are now written out before synthesis. Captions keep the original text.
- `search_video`: numbers match whole (`337,30` no longer matches `1.337,30`), `R$ 1.299,90` and spoken "reais e centavos"
  forms are found, and a miss on a number lists the values that do appear instead of nothing.
- Render review: fewer false positives (text near the edge, small lettering on black, artwork aligned to the 8 px grid),
  non-square pixels are flagged, and the automatic cycle stops after 2 corrections unless more are asked for.
- Creative memory: preferences stay in their domain, a project exception no longer leaks to the profile, the current request
  wins over an older preference, a newer contrary opinion takes over, and caption preferences apply to styles and cuts.
- `search_video` answers natural-language questions (including "after/before X"), ranks whole-word and exact matches
  first, and accepts `start_time`, `end_time`, `limit` and `page`.
- `track_objects`: fewer identity swaps when subjects cross (motion prediction; measured on injected detections only) and it
  now says when `max_frames` stopped it before the end.
- `export_project` format `pacote`: a Kdenlive/MLT project with its media beside it and relative paths, so the folder can
  be moved (the plain `kdenlive` export still points at the originals).
- Speech cuts no longer delete phrases that differ in a negation, price or condition, nor split words (pt-BR word lists);
  reframing uses blurred margins when a crop would hide faces, product or on-screen text.
- Music analysis: hi-hat subdivisions no longer hijack the tempo as often, and key confidence is capped when the relative
  key is as likely (measured on a synthetic ground truth; 140 and 160 BPM still read as half).
- Exports: overlays and muted clips are correct in MLT/Kdenlive (also under a pt_BR locale); the .blend keeps colours,
  overlay size and markers; valid EDL dissolves; the DaVinci folder includes images. See `docs/EXPORTS.md`.
- Fixed: the `kdenlive` export was plain MLT, which Kdenlive hangs on. It is now a native Kdenlive project (tracks, bin,
  dissolves, levels, overlays), loaded and rendered by Kdenlive itself in the tests; `pacote` uses it too.
- `compare_versions` lists where two renders differ, with frames; `extract_dialogue` flags overlapping voices and trims edge
  silence. `benchmarks/product_cases.py` runs seven product cases end to end.
- Library: `search_content` finds speech, on-screen text, objects and tags across sources with timestamps and evidence;
  declared usage rights; missing or changed sources are flagged.
- `find_highlights`: highlights from recordings using markers, visual change, sound jumps and terms, without duplicates and
  with an editable montage. Recorded files only; no live events or OBS connection.
- Music: comparable versions that edit one part or section and keep the rest note for note, fixed technical checks and a blind
  A/B listening sheet (`music_version`, `music_listening_sheet`). Synthetic sound only; nobody has judged it yet.
- Direction: briefs with required, forbidden and preserved content, two explained cut proposals, preference suggestions from
  the approved version (always confirmed, with undo). Term rules work on transcribed speech only.
- `motion_sequence`: multi-scene Blender animations filled from the project brief, re-rendering only changed scenes, with
  checked alpha; decimal-comma counters keep the comma.
- Dashboard: find a moment, turn it into a project, trim cuts and fix captions, then preview, export and restore earlier
  versions.
- `save_timeline` accepts `base_version` and refuses to write over a newer version.
- Optional generators (`generate` group): discovery, explained selection and local Supertonic narration in an isolated
  process with timeout, cancellation and promotion of validated output only.
- Local, optional and disabled simulation of segmented rendering with a coordinator and isolated workers; it is slower than
  the plain render on this computer.
- Campaigns: one data and brand registry drives short videos and carousels, rebuilds only dependent pieces, blocks conflicts
  with recorded speech, and exports a delivery package without originals or personal paths.
- `benchmarks/lab.py` runs the benchmarks into comparable reports and flags regressions; 2.0 projects are proven to open,
  render, undo and export on the current code.
- English and Spanish versions from supplied translations with fact checks, captions and measured synthetic voice-over;
  conservative restoration of an audio excerpt with before/after figures.
- Fixed: voice cleaning without the neural denoiser shifted the audio 25 ms late.
- `vignette_over` (3D title with alpha and a controlled camera over a video) and a local `metrics` group (CSV/JSON import per
  piece version, pre-registered comparison with sample size and 95% intervals, preference only on confirmation).
- Editing copilot: measurable profile of an authorised reference, two original openings and Portuguese commands with
  preview, apply, cancel and undo.
- Declarative local extensions (disabled until enabled; not a sandbox) and a portable review package that relinks media and
  refuses decisions or edits made on an old version.
- Fixed: a job submitted while the worker was trimming the cache could stay queued.
- `benchmarks/studio_journey.py`: an end-to-end journey from a 3.0 campaign to a reopened package, with synthetic media.
- Fixed: a required "Não ..." sentence no longer conflicts with an unrelated forbidden offer, "Até ..." stays with its claim,
  and spoken prices are compared by value.
- Music analysis picks the tempo octave from low-band attack patterns (140/160 BPM no longer read as 70/80 in common grooves)
  and reports `alternative` and `octave_confidence` when both readings are plausible.
- Fixed: "10%" is no longer read as "R$ 10", a retracted price no longer counts as said, and the currency symbol stays on
  the same line as its value.
- Fixed: several clients starting at once on a new install could fail with "database is locked".
- Narration is now repeatable: the same text, voice and settings give the same audio (the seed comes from the text).
- `narrate(style="natural")`: several takes per sentence, chosen by local transcription and measured pitch, with shorter
  punctuation-based pauses. Several times slower; the default narration is unchanged.
- Search marks a part-of-word hit as `partial` and lists `not_indexed` when speech or on-screen text could not be read.
- Reais amounts are expanded before synthesis while captions keep the written form, ASS titles are fitted with font metrics,
  and the render review reports long pauses (`pause_budget`) and black bars in vertical video (`portrait_bars`).
- `preview_midi`: a technical WAV preview (with aligned stems) of MIDI without any studio; generated MIDI no longer has
  overlapping repeated notes cutting each other off, and tracks end with the last bar.
- `measure_av_sync`: offset and drift between picture and sound, from flash/beep or clap markers.
- Fixed, measured by `benchmarks/perception_video.py`: a flash is no longer a cut; a fast pan is no longer reported as
  dissolves; 2 s dissolves, slow zooms (3% per second) and camera shake are now detected. Short dissolves out of a moving
  shot are still missed.
- Fixed: long silence before the speech made the language detection guess and invent sentences; silence at the ends is now
  trimmed before Whisper (times stay on the original clock).
- Model downloads resume where they stopped when the server confirms the file is the same, restart openly otherwise, and are
  refused up front when disk space is short.
- One public name, one install, `omnivision setup` as the single report and model download with consent. Technical names unchanged.
- Per-operation requirements (`get_capabilities(details=true)`); proofs expire when the environment changes.
- `list_genres`, `genre_profile` and `generate_midi` work without SONORA.
- Studio answers are validated per action; a broken or empty answer can no longer certify the studio or be reported as success.
- The analysis summary follows the same requirements as each operation, FFprobe included.
- Fixed: creation reported available with a missing studio; a REAPER result changing the state of audio analysis.
- `creation.music` is now `partial` when studio operations cannot run; `run_diagnostics` of a test that cannot run returns `ok: false`.

## 1.1.0 — unreleased

Security, installation and quality. No tool or operation was removed or renamed.

### Added
- The four MCP annotations on all 15 tools ([docs/MCP_ANNOTATIONS.md](docs/MCP_ANNOTATIONS.md)) and typed choices for mode-like arguments.
- `omnivision demo`; `doctor` reports versions, NVENC, free disk and how to fix what is missing.
- Catalogued `ocr-latin` model with a pinned checksum.
- CI, CodeQL, dependency audit, Dependabot, ruff and gradual mypy.

### Fixed
- OCR no longer downloads a model the first time a tool runs.
- A non-local `ollama_url` such as `http://127.0.0.1.example.com` is now refused.
- The cache limit is applied automatically; `worker.log` is rotated; atomic writes leave no temporary file behind.
- Exporting subtitles again no longer overwrites a file that was edited; an identical export writes nothing (JSON created a new file on every repeat); two simultaneous exports never truncate each other.
- Every tool error reached the MCP client as `Error executing tool <name>`, without the reason (since 1.0.0).
- Release-hosted models are checked against SHA-256 values in the code, not only against the first download.
- A test that depended on execution order.

### Changed behaviour
- `page_size` in `get_timeline` is capped at 500 and `extract_frames` accepts at most 48 timestamps.
- `~/.kube`, `~/.docker` and `~/.config/gcloud` are blocked by default.
- Invalid values for `mode`, `aspect`, `action`, `area`, `export` and `image` are rejected by the tool schema.

## 1.0.0 — 2026-12-22

A 0.1.0 analisava. Esta versão também cria, edita, revisa e lembra.

### Novo
- **Produção completa:** `produce_video` vai do pedido ao vídeo final, com revisão e projeto editável.
- **Edição não destrutiva:** timeline universal, versões, prévias, render em trechos e retomada depois de queda.
- **Estilo:** extração da técnica de uma referência e aplicação em outra mídia; estilos salvos e combinados.
- **Análise:** edição, cor, tipografia, efeitos sonoros, conteúdo por texto livre, rostos, pose e enquadramento.
- **Memória criativa:** preferências por projeto, domínio ou gerais, com origem, confiança e histórico.
- **Direção:** briefing, roteiro, storyboard, pré-produção, variações, reenquadramento e cortes curtos de vídeo longo.
- **Criação:** peças gráficas em SVG, motion graphics e cenas no Blender, música no REAPER pelo SONORA, narração e limpeza de voz.
- **Controle de qualidade:** mede a entrega, separa defeito técnico de escolha artística e corrige em ciclos limitados.
- **Programas:** Remotion, Natron, Krita, Inkscape, OTIO, Kdenlive/MLT, EDL, `.blend` e entrega para o DaVinci Resolve.
- **Operação:** fila persistente, cinco modos de desempenho, painel local, acervo, backup, atualização com reversão e desinstalação.
- Quatro ferramentas MCP (`produce_video`, `creative_memory`, `jobs`, `get_capabilities`) e a skill `omnivision-studio`.

### Mudou
- Análise `standard` de um Reel de 20 s caiu de 33 s para 21 s, com menos CPU e memória.
- O cache considera o código: mudar um algoritmo invalida só o resultado antigo.
- `docs/TOOLS.md` virou `docs/MCP_TOOLS.md`, e `docs/MODELS.md` virou `docs/MODEL_CATALOG.md`.

### Corrigido
- Queda do Python (código 139) quando dois processos usavam o librosa pela primeira vez ao mesmo tempo.
- Falha passageira do Whisper na GPU agora é repetida antes de usar a CPU.
- Testes que dependem de modelos são pulados quando os modelos não estão instalados.

### Compatibilidade
- As 11 ferramentas e as operações da 0.1.0 continuam com os mesmos nomes.

## 0.1.0 — 2026-12-22
- Primeira versão: servidor MCP (STDIO/HTTP), CLI, análise audiovisual, cache compartilhado,
  integração com Claude Code, Claude Desktop e Codex, skill `omnivision-analysis`, scripts, testes e
  benchmark.
