#!/usr/bin/env bash
# Instala o OmniVision (idempotente). Opções: --no-clients --no-models
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
CLIENTS=1 MODELS=1
for arg in "$@"; do case "$arg" in --no-clients) CLIENTS=0;; --no-models) MODELS=0;; *) echo "opção desconhecida: $arg" >&2; exit 2;; esac; done
for dep in ffmpeg ffprobe uv; do command -v "$dep" >/dev/null || { echo "Falta '$dep'. Arch/CachyOS: sudo pacman -S ffmpeg uv" >&2; exit 1; }; done
command -v whisper-cli >/dev/null || echo "aviso: whisper-cli ausente (transcrição ficará indisponível)"
[ -x "$ROOT/.venv/bin/python" ] || uv venv --python 3.13 "$ROOT/.venv"
if [ -f "$ROOT/requirements.lock" ]; then uv pip install --python "$ROOT/.venv/bin/python" -r "$ROOT/requirements.lock"; fi
uv pip install --python "$ROOT/.venv/bin/python" -e "$ROOT[dev]"
mkdir -p "$HOME/.local/bin"
ln -sfn "$ROOT/.venv/bin/omnivision" "$HOME/.local/bin/omnivision"
[ "$MODELS" = 1 ] && "$ROOT/scripts/download_models.sh"
[ "$CLIENTS" = 1 ] && "$ROOT/scripts/setup_clients.sh"
"$HOME/.local/bin/omnivision" doctor
