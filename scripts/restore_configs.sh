#!/usr/bin/env bash
# Restaura um backup: restore_configs.sh [diretório] (padrão: o mais recente).
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
base="$HOME/.local/share/omnivision/backups"
dir="${1:-$(ls -1d "$base"/*/ 2>/dev/null | sort | tail -1)}"
[ -f "$dir/manifest.json" ] || { echo "Backup não encontrado em '$base'." >&2; exit 1; }
echo "Restaurar de $dir sobrescreve as configurações atuais dos clientes:"
python3 -c 'import json,sys;print("\n".join(json.load(open(sys.argv[1])).values()))' "$dir/manifest.json"
read -r -p "Continuar? [s/N] " ok; [ "$ok" = s ] || exit 0
python3 - "$dir" <<'PY'
import json, shutil, sys
from pathlib import Path
d = Path(sys.argv[1])
for name, target in json.loads((d / "manifest.json").read_text()).items():
    shutil.copy2(d / name, target)
    print("restaurado", target)
PY
