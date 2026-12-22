#!/usr/bin/env bash
# Atualiza a partir do repositório, testa e reverte se falhar. --yes não pergunta. A memória criativa é copiada antes.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
cd "$ROOT"
[ -z "$(git status --porcelain)" ] || { echo "Há alterações locais; faça commit ou stash antes." >&2; exit 1; }
prev="$(git rev-parse HEAD)"
git fetch --tags origin
git log --oneline "HEAD..@{u}"
[ -n "$(git log --oneline 'HEAD..@{u}')" ] || { echo "Já atualizado."; exit 0; }
if [ "${1:-}" != "--yes" ]; then read -r -p "Aplicar essas alterações? [s/N] " ok; [ "$ok" = s ] || exit 0; fi
.venv/bin/omnivision backup
deps() { [ ! -f requirements.lock ] || uv pip install --python .venv/bin/python -q -r requirements.lock; uv pip install --python .venv/bin/python -q -e ".[dev]"; }
rollback() { echo "Falhou; voltando para $prev" >&2; git reset --hard "$prev"; deps; }
trap rollback ERR
git merge --ff-only '@{u}'
deps
.venv/bin/python -m pytest -q -x -n 4 --dist worksteal tests/test_core.py tests/test_mcp.py
.venv/bin/omnivision doctor
