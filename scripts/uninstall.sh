#!/usr/bin/env bash
# Remove integrações e executável. --purge apaga também cache, modelos e exportações.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
"$ROOT/.venv/bin/python" "$ROOT/scripts/setup_clients.py" --remove
rm -f "$HOME/.local/bin/omnivision"
if [ "${1:-}" = "--purge" ]; then
  read -r -p "Apagar ~/.cache/omnivision e ~/.local/share/omnivision (inclui exportações e backups)? [s/N] " ok
  [ "$ok" = s ] && rm -rf "$HOME/.cache/omnivision" "$HOME/.local/share/omnivision"
fi
echo "Removido. O repositório em $ROOT foi mantido."
