#!/usr/bin/env bash
# Diagnóstico.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
exec "$ROOT/.venv/bin/omnivision" doctor
