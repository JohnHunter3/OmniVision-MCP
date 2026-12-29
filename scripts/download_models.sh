#!/usr/bin/env bash
# Baixa os modelos locais (checksum registrado no primeiro download).
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
"$ROOT/.venv/bin/omnivision" models install "${@:-all}"
