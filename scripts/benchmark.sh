#!/usr/bin/env bash
# Benchmark reproduzível.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
exec "$ROOT/.venv/bin/python" "$ROOT/benchmarks/benchmark.py" "$@"
