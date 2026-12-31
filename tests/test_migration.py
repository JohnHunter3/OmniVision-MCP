"""Prova de migração: projeto criado pelo código da 1.1.0 continua utilizável no código atual."""

import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from omnivision import projects, workflow
from omnivision.media import get_metadata

ROOT = Path(__file__).parents[1]
OLD = "435ab8a"  # 1.1.0, a última linha pública antes desta
# roda só com o código antigo no PYTHONPATH: cria o projeto como a 1.1.0 criava
CREATE = """
import json, sys
import omnivision
from omnivision import projects, workflow
video, old_src = sys.argv[1:]
assert omnivision.__file__.startswith(old_src), omnivision.__file__
projects.create_project("Legado 1.1", sources=[video], brief={"objective": "demo"})
tl = {"width": 320, "height": 568, "fps": 30, "video": [{"src": video, "in": 0, "out": 2}]}
projects.save_timeline("Legado 1.1", tl, "montagem 1.1")
workflow.edit_project("Legado 1.1", "set", {"video": [{"src": video, "in": 0, "out": 1.5}]})
print(json.dumps(projects.load_timeline("Legado 1.1")))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="a versão 2.0 nunca rodou no Windows: não há projeto antigo a migrar")
def test_project_from_2_0_survives_the_current_code(tmp_path, isolated):
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", OLD, "src"], capture_output=True)
    if archive.returncode:
        pytest.skip(f"revisão {OLD} indisponível neste clone (histórico raso)")
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(tmp_path / "old", filter="data")
    video = tmp_path / "cor.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x568:r=30:d=3", "-f", "lavfi", "-i",
                    "sine=f=330:d=3", "-shortest", "-pix_fmt", "yuv420p", str(video)], check=True)
    old_src = str(tmp_path / "old/src")
    made = subprocess.run([sys.executable, "-c", CREATE, str(video), old_src], capture_output=True, text=True,
                          env=os.environ | {"PYTHONPATH": old_src}, cwd=tmp_path, encoding="utf-8")
    assert made.returncode == 0, made.stderr
    old_timeline = json.loads(made.stdout.strip().splitlines()[-1])
    name = "Legado 1.1"
    folder = projects.folder(name)
    before = {f.name: f.read_bytes() for f in (folder / "versions").iterdir()}
    source = video.read_bytes()

    opened = projects.get_project(name)
    assert opened["timeline_version"] == 2 and [s["state"] for s in opened["sources"]] == ["ok"]
    assert opened["brief"] == {"objective": "demo"} and [v["note"] for v in opened["versions"]] == ["montagem 1.1", "set"]
    assert projects.load_timeline(name) == old_timeline

    preview = workflow.render_preview(name)
    assert preview["version"] == 2 and get_metadata(preview["path"])["duration_s"] == pytest.approx(1.5, abs=0.1)

    assert workflow.edit_project(name, "set", {"video": [{"src": str(video), "in": 0.5, "out": 1.5}]})["version"] == 3
    assert projects.restore_version(name, 2)["version"] == 4  # desfazer
    assert projects.load_timeline(name) == old_timeline

    exported = workflow.export_project(name, ["otio", "kdenlive"])
    files = sorted((folder / "editable").rglob("*.otio")) + sorted((folder / "editable").rglob("*.kdenlive"))
    assert len(files) >= 2 and all(f.stat().st_size for f in files), exported

    reopened = projects.get_project(name)  # releitura do disco
    assert reopened["timeline_version"] == 4 and projects.load_timeline(name, 4) == old_timeline
    assert all((folder / "versions" / n).read_bytes() == b for n, b in before.items())  # histórico antigo intacto
    assert video.read_bytes() == source
