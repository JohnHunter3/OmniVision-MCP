#!/usr/bin/env bash
# Backup das configurações dos clientes.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
cd "$ROOT/scripts" && exec "$ROOT/.venv/bin/python" -c "import setup_clients as s; s.backup()"
