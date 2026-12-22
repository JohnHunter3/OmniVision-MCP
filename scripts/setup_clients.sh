#!/usr/bin/env bash
# Registra o MCP e a skill nos clientes (com backup).
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
exec "$ROOT/.venv/bin/python" "$ROOT/scripts/setup_clients.py" "$@"
