## 2026-12-30 — 5.0.0

Stable release from `release/5.0.0` through [PR #3](https://github.com/JohnHunter3/OmniVision-MCP/pull/3), tag `v5.0.0`. It contains PRs #1 and #2. Open: human listening, real footage, a second machine, editors opened in their windows, PyPI.

## 2026-12-29 — 1.1.0 candidate

Branch `feat/v1.1.0`, [PR #1](https://github.com/JohnHunter3/OmniVision-MCP/pull/1). The maintainer reported 174 local tests passed. CI and Security passed at `d38b268`. Report and pending items: `docs/RELEASE_1.1.0.md`.

# Estado do desenvolvimento

Arquivo de retomada: leia antes de continuar.

- **Branches:** `main` tem a versão publicada (tag `v5.0.0`).
- **Marcos do plano mestre:** todos implementados. O que falta depende de uso real nos aplicativos ([TASKS.md](TASKS.md)).
- **Estado por área:** [docs/LIMITATIONS.md](docs/LIMITATIONS.md). **Evidências:** [TEST_RESULTS.md](TEST_RESULTS.md).

## Retomar

1. `git status` e `git log --oneline -5`.
2. `.venv/bin/python -m pytest -q -n 4 --dist worksteal` (cerca de 4 min).
3. Primeiro item aberto de `TASKS.md`.

## Antes de publicar uma versão

1. Suíte completa e `scripts/validate.py` (12 cenários, cerca de 15 min, tudo em pasta isolada).
2. `scripts/gen_tools_doc.py` se alguma operação mudou.
3. Versão em `src/omnivision/__init__.py` e `CHANGELOG.md`.
4. `git ls-files` sem mídia, cache, banco ou credencial.

## Cuidados

- Não rode dois testes musicais com o REAPER ao mesmo tempo e nunca encerre um REAPER que o OmniVision não abriu.
- Não edite `src/` durante uma validação: a impressão digital do código muda e o cache recalcula.
- Decisões técnicas: [DECISIONS.md](DECISIONS.md).
