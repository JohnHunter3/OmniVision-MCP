#!/usr/bin/env bash
# Baixa os modelos locais (checksum registrado no primeiro download).
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
"$ROOT/.venv/bin/omnivision" models install "${@:-all}"
# o OCR baixa seus modelos na primeira inicialização
"$ROOT/.venv/bin/python" -c "from omnivision.ocr import engine; engine()"
