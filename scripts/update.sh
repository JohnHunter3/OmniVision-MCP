#!/usr/bin/env bash
# Atualiza a partir do repositório, testa e reverte se falhar.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
cd "$ROOT"
[ -z "$(git status --porcelain)" ] || { echo "Há alterações locais; faça commit ou stash antes." >&2; exit 1; }
prev="$(git rev-parse HEAD)"
git fetch --tags origin
git log --oneline "HEAD..@{u}"
[ -n "$(git log --oneline 'HEAD..@{u}')" ] || { echo "Já atualizado."; exit 0; }
read -r -p "Aplicar essas alterações? [s/N] " ok; [ "$ok" = s ] || exit 0
rollback() { echo "Falhou; voltando para $prev" >&2; git reset --hard "$prev"; uv pip install --python .venv/bin/python -e ".[dev]"; }
trap rollback ERR
git merge --ff-only '@{u}'
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest -q
.venv/bin/omnivision doctor
