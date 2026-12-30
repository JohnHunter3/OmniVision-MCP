"""Versão curta da jornada integrada (benchmarks/studio_journey.py --curto). Critérios no próprio roteiro."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from omnivision import models

ROOT = Path(__file__).resolve().parents[1]


def previous_available() -> bool:
    """A jornada começa no código da 3.0: num clone raso ele não existe."""
    return subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", "5ed73f5^{commit}"],
                          capture_output=True).returncode == 0


@pytest.mark.skipif(not (models.path_of("tts-supertonic") and previous_available()),
                    reason="precisa da voz local e do histórico da 3.0")
@pytest.mark.skipif("PYTEST_XDIST_WORKER" in os.environ, reason="jornada pesada (~160 s sozinha, mais de 900 s disputando a "
                    "máquina): rode em série, `pytest tests/test_studio_journey.py`")
def test_short_journey(tmp_path):
    done = subprocess.run([sys.executable, str(ROOT / "benchmarks" / "studio_journey.py"), "--curto",
                           "--manter", str(tmp_path / "jornada")], capture_output=True, text=True, timeout=900,
                          env=os.environ | {"PYTHONPATH": str(ROOT / "src"), "HF_HUB_OFFLINE": "1"})
    assert done.stdout.strip(), done.stderr[-2000:]
    result = json.loads(done.stdout)
    failed = {k: v["evidencia"] for k, v in result["passos"].items() if not v["ok"]}
    assert result["ok"], json.dumps(failed, ensure_ascii=False)[:3000]
