#!/usr/bin/env bash
# Remove integrações e executável. Memória, projetos e estilos ficam sempre.
# --purge apaga também cache, modelos e exportações (pergunta antes; --yes responde sim).
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
PURGE=0 YES=0 CLIENTS=1
for arg in "$@"; do case "$arg" in --purge) PURGE=1;; --yes) YES=1;; --no-clients) CLIENTS=0;; *) echo "opção desconhecida: $arg" >&2; exit 2;; esac; done
[ "$CLIENTS" = 0 ] || "$ROOT/.venv/bin/python" "$ROOT/scripts/setup_clients.py" --remove
LINK="$HOME/.local/bin/omnivision"
if [ -L "$LINK" ] && [ "$(readlink -f "$LINK")" = "$(readlink -f "$ROOT/.venv/bin/omnivision")" ]; then rm -f "$LINK"; fi
if [ "$PURGE" = 1 ]; then
  CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/omnivision" DATA="${XDG_DATA_HOME:-$HOME/.local/share}/omnivision"
  echo "Serão apagados:"; du -sh "$CACHE" "$DATA" 2>/dev/null || true
  if [ "$YES" = 1 ]; then ok=s; else read -r -p "Apagar cache, modelos e exportações? (backups e memória ficam) [s/N] " ok; fi
  if [ "$ok" = s ]; then
    "$ROOT/.venv/bin/omnivision" backup >/dev/null || { echo "O backup da memória falhou; nada foi apagado." >&2; exit 1; }
    rm -rf "$CACHE"
    find "$DATA" -mindepth 1 -maxdepth 1 ! -name backups ! -name 'studio.db*' -exec rm -rf {} +
  fi
fi
echo "Removido. O repositório em $ROOT e a pasta do estúdio com os projetos foram mantidos, assim como memória e backups."
