"""Projeto editável que continua abrindo depois de ser movido: mídia ao lado, com caminho relativo."""

import shutil
import subprocess
from pathlib import Path

import pytest

from omnivision import host, media, projects, workflow


@pytest.mark.skipif(not host.find_program("melt"), reason="melt ausente")
def test_packaged_project_renders_after_being_moved(isolated, tmp_path):
    originals = tmp_path / "Meus Vídeos"
    originals.mkdir()
    src = originals / "aula número 1.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4",
                    "-f", "lavfi", "-i", "sine=d=4", "-pix_fmt", "yuv420p", "-shortest", str(src)], check=True)
    pid = projects.create_project("mover", sources=[str(src)])["project"]
    projects.save_timeline(pid, {"width": 320, "height": 180, "fps": 30, "video": [{"src": str(src), "in": 1, "out": 3}]})
    package = Path(workflow.export_project(pid, ["pacote"])["files"]["pacote"])
    moved = tmp_path / "outro lugar" / "pacote movido"
    shutil.copytree(package.parent, moved)
    shutil.rmtree(originals)
    shutil.rmtree(package.parent)
    project_file = moved / package.name
    assert str(tmp_path / "Meus") not in project_file.read_text(encoding="utf-8")
    out = tmp_path / "saida.mp4"
    subprocess.run([host.find_program("melt"), str(project_file), "-consumer", f"avformat:{out}", "vcodec=libx264", "acodec=aac"],
                   check=True, capture_output=True, timeout=300)
    meta = media.get_metadata(str(out))
    assert meta["duration_s"] == pytest.approx(2.0, abs=0.1) and meta["audio_tracks"]
    frame = media.load_frame(str(out), 1.0, 320)[0]
    assert frame.std() > 20  # a mídia apareceu; sem ela o melt entrega tela lisa
