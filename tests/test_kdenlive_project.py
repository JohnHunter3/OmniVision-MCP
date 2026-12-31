"""O .kdenlive tem de abrir no Kdenlive, não só no melt: aqui o próprio Kdenlive carrega e renderiza o projeto, sem tela."""

import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from omnivision import host, media, projects, workflow


@pytest.fixture
def exported(isolated, tmp_path):
    folder = tmp_path / "Meus Vídeos"
    folder.mkdir()
    src = folder / "aula número 1.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6",
                    "-f", "lavfi", "-i", "sine=d=6", "-pix_fmt", "yuv420p", "-shortest", str(src)], check=True)
    pid = projects.create_project(f"nativo {tmp_path.name}", sources=[str(src)])["project"]
    projects.save_timeline(pid, {"width": 320, "height": 180, "fps": 30, "video": [
        {"src": str(src), "in": 0, "out": 2}, {"src": str(src), "in": 3, "out": 5, "transition": {"type": "dissolve", "duration": 0.5}}]})
    return Path(workflow.export_project(pid, ["kdenlive"])["files"]["kdenlive"])


def test_has_what_kdenlive_requires(exported):
    root = ET.parse(exported).getroot()
    props = lambda el: {p.get("name"): p.text for p in el.findall("property")}
    bin_list = root.find("playlist[@id='main_bin']")
    assert props(bin_list)["kdenlive:docproperties.version"] == "1.1"
    assert props(root.findall("tractor")[-1])["kdenlive:projectTractor"] == "1"
    sequence = next(t for t in root.findall("tractor") if "kdenlive:uuid" in props(t))
    assert sequence.get("id") == props(sequence)["kdenlive:uuid"] == props(bin_list)["kdenlive:docproperties.activetimeline"]
    assert any(e.get("producer") == sequence.get("id") for e in bin_list.findall("entry"))
    ids = {e.get("id") for e in root}
    assert all(e.get("producer") in ids for e in root.iter("entry"))


def check_render(out: Path) -> None:
    meta = media.get_metadata(str(out))
    assert meta["duration_s"] == pytest.approx(3.5, abs=0.15) and meta["audio_tracks"]
    assert media.load_frame(str(out), 1.0, 320)[0].std() > 20  # sem a mídia sairia tela lisa
    assert media.audio_samples(out, 8000).std() > 0.01


@pytest.mark.skipif(not host.find_program("melt"), reason="melt ausente")
def test_melt_renders_it(exported, tmp_path):
    out = tmp_path / "melt.mp4"
    subprocess.run([host.find_program("melt"), str(exported), "-consumer", f"avformat:{out}", "vcodec=libx264", "acodec=aac"],
                   check=True, capture_output=True, timeout=300)
    check_render(out)


@pytest.mark.skipif(not shutil.which("kdenlive"), reason="kdenlive ausente")
def test_kdenlive_loads_and_renders_it(exported, tmp_path):
    home, out = tmp_path / "home", tmp_path / "kdenlive.mp4"
    env = os.environ | {"HOME": str(home), "XDG_CONFIG_HOME": str(home / "c"), "XDG_DATA_HOME": str(home / "d"),
                        "XDG_CACHE_HOME": str(home / "k"), "QT_QPA_PLATFORM": "offscreen", "DISPLAY": ":0"}  # MLT 7.30 exige um DISPLAY
    home.mkdir()
    run = subprocess.run(["kdenlive", "--render", str(exported), str(out)], env=env, capture_output=True, text=True, timeout=240, encoding="utf-8")
    assert out.is_file(), run.stderr[-1500:]
    check_render(out)


@pytest.mark.skipif(not shutil.which("kdenlive"), reason="kdenlive ausente")
def test_kdenlive_accepts_overlay_music_speed_and_the_package(isolated, tmp_path):
    src, music, logo = tmp_path / "v.mp4", tmp_path / "música.wav", tmp_path / "selo.png"
    for args in (["-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=8", "-f", "lavfi", "-i", "sine=d=8", "-pix_fmt", "yuv420p", "-shortest", str(src)],
                 ["-f", "lavfi", "-i", "sine=f=220:d=8", str(music)],
                 ["-f", "lavfi", "-i", "color=c=red:s=64x64", "-frames:v", "1", str(logo)]):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)
    pid = projects.create_project(f"completo {tmp_path.name}", sources=[str(src)])["project"]
    projects.save_timeline(pid, {"width": 320, "height": 180, "fps": 30,
        "video": [{"src": str(src), "in": 0, "out": 2}, {"src": str(src), "in": 4, "out": 8, "speed": 2}],
        "overlays": [{"src": str(logo), "at": 0.5, "in": 0, "out": 2, "rect": [0.7, 0.1, 0.2, 0.3], "opacity": 1}],
        "audio": [{"src": str(music), "at": 0, "in": 0, "out": 4, "gain_db": -12, "role": "music"}]})
    package = Path(workflow.export_project(pid, ["pacote"])["files"]["pacote"])
    home, out = tmp_path / "home", tmp_path / "completo.mp4"
    home.mkdir()
    env = os.environ | {"HOME": str(home), "XDG_CONFIG_HOME": str(home / "c"), "XDG_DATA_HOME": str(home / "d"),
                        "XDG_CACHE_HOME": str(home / "k"), "QT_QPA_PLATFORM": "offscreen", "DISPLAY": ":0"}  # MLT 7.30 exige um DISPLAY
    run = subprocess.run(["kdenlive", "--render", str(package), str(out)], env=env, capture_output=True, text=True, timeout=240, encoding="utf-8")
    assert out.is_file(), run.stderr[-1500:]
    meta = media.get_metadata(str(out))
    assert meta["duration_s"] == pytest.approx(4.0, abs=0.15) and meta["audio_tracks"]
    frame = media.load_frame(str(out), 1.0, 320)[0]
    b, g, r = frame[30, 255]  # centro do selo vermelho
    assert r > 180 and g < 80 and b < 80
