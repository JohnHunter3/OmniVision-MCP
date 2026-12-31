"""A camada de sistema operacional: um lugar só, e o mesmo comportamento em qualquer sistema."""

import ast
import re
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from omnivision import host
from omnivision.core import OmniError, safe_path

SRC = Path(host.__file__).parent
ONLY_HERE = re.compile(r"\b(?:fcntl|msvcrt|_winapi|killpg|start_new_session|creationflags|symlink_to|pread|getrusage)\b"
                       r"|^\s*import resource\b|sys\.platform|platform\.system|os\.name\b|/proc/|\bfc-(?:list|match)\b", re.M)


def test_no_other_module_deals_with_the_operating_system():
    found = {f.name: ONLY_HERE.findall(f.read_text(encoding="utf-8")) for f in SRC.glob("*.py") if f.name != "host.py"}
    assert {k: v for k, v in found.items() if v} == {}


def test_lock_excludes_another_process_and_is_released_when_it_dies(tmp_path):
    path = tmp_path / "x.lock"
    code = ("import sys,time;from omnivision import host;fh=open(sys.argv[1],'a');"
            "print(host.try_lock(fh),flush=True);time.sleep(60)")
    other = subprocess.Popen([sys.executable, "-c", code, str(path)], stdout=subprocess.PIPE, text=True, **host.own_group())
    try:
        assert other.stdout.readline().strip() == "True"
        with open(path, "ab") as fh:
            assert not host.try_lock(fh)
            host.kill_tree(other)
            limit = time.monotonic() + 10
            while not (got := host.try_lock(fh)) and time.monotonic() < limit:
                time.sleep(0.05)
            assert got
            host.unlock(fh)
        with open(path, "ab") as again:
            assert host.try_lock(again)
    finally:
        host.kill_tree(other)
        other.stdout.close()


def _running(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def test_kill_tree_also_ends_the_children():
    child = "import time;time.sleep(60)"
    code = f"import subprocess,sys;p=subprocess.Popen([sys.executable,'-c',{child!r}]);print(p.pid,flush=True);p.wait()"
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, **host.own_group())
    pid = int(proc.stdout.readline())
    host.kill_tree(proc)
    proc.stdout.close()
    limit = time.monotonic() + 10
    while _running(pid) and time.monotonic() < limit:
        time.sleep(0.05)
    assert not _running(pid)


def test_background_process_starts_and_writes_its_log(tmp_path):
    log = tmp_path / "log"
    with open(log, "ab") as out:
        host.start_background([sys.executable, "-c", "print('vivo')"], out)
    limit = time.monotonic() + 20
    while b"vivo" not in log.read_bytes() and time.monotonic() < limit:
        time.sleep(0.05)
    assert b"vivo" in log.read_bytes()


def test_link_to_a_file_and_to_a_folder(tmp_path):
    (tmp_path / "pasta com espaço").mkdir()
    (tmp_path / "pasta com espaço/a.txt").write_text("olá", encoding="utf-8")
    host.link(tmp_path / "atalho", tmp_path / "pasta com espaço")
    host.link(tmp_path / "b.txt", tmp_path / "pasta com espaço/a.txt")
    assert (tmp_path / "atalho/a.txt").read_text(encoding="utf-8") == (tmp_path / "b.txt").read_text(encoding="utf-8") == "olá"


def test_folders_follow_xdg_and_differ_by_kind(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert host.app_dir("data") == tmp_path / "omnivision"
    for k in ("CACHE", "DATA", "CONFIG"):
        monkeypatch.delenv(f"XDG_{k}_HOME", raising=False)
    assert host.app_dir("cache") != host.app_dir("data")
    assert all(host.app_dir(k).is_relative_to(Path.home()) for k in ("cache", "data", "config"))


def test_memory_and_fonts_are_readable():
    assert host.ram_available_mb() > 0 and host.peak_ram_mb() > 0
    families = host.font_families()
    assert families and Path(host.font_file(families[0], 700)).is_file()


def test_network_folder_is_refused_before_it_is_opened(isolated, monkeypatch):
    monkeypatch.setattr(host, "WINDOWS", True)
    for path in (r"\\servidor\pasta\v.mp4", "//servidor/pasta/v.mp4", r"\\?\UNC\servidor\pasta\v.mp4", r" \\servidor\p\v.mp4"):
        with pytest.raises(OmniError, match="pastas de rede"):
            safe_path(path)


def test_extensions_do_not_run_without_isolation(isolated, monkeypatch):
    from omnivision.extensions import run_extension
    monkeypatch.setattr(host, "sandbox_problem", lambda: "motivo")
    with pytest.raises(OmniError, match="só rodam isoladas, e aqui não dá: motivo"):
        run_extension("hello", "greet")


@pytest.mark.parametrize("windows, wanted", [(True, "Blender Foundation/Blender 5.10/blender.exe"), (False, None)])
def test_newest_program_outside_the_path_is_found(monkeypatch, tmp_path, windows, wanted):
    for v in ("4.2", "5.3", "5.10"):
        exe = tmp_path / f"Blender Foundation/Blender {v}/blender.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
    monkeypatch.setattr(host, "LINUX", False)
    monkeypatch.setattr(host, "WINDOWS", windows)
    monkeypatch.setattr(host.shutil, "which", lambda n: None)
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path))
    monkeypatch.delenv("PROGRAMFILES(X86)", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "ninguem")
    found = host.find_program("blender")
    assert found == str(tmp_path / wanted) if windows else not found or found.startswith("/Applications")


def test_every_system_explains_how_to_install_what_is_required():
    assert all(host._INSTALL[s].get(p) for s in ("Linux", "Windows", "macOS") for p in ("ffmpeg", "ffprobe", "whisper-cli"))


def test_doctor_reports_an_ffmpeg_without_captions():
    from omnivision.cli import missing_filters
    listing = " .. ass               V->V       Render ASS subtitles.\n T. rubberband        A->A       Apply time-stretching.\n"
    assert missing_filters(listing) == ["vídeo HDR (zscale)"]
    assert len(missing_filters("")) == 3


def test_text_files_always_name_their_encoding():
    """O verificador do ruff só enxerga o que tem tipo conhecido; sem encoding, o Windows usa cp1252."""
    loose = []
    for f in SRC.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            name = getattr(n.func, "attr", "") if isinstance(n, ast.Call) else ""
            if name in ("read_text", "write_text") and not any(k.arg == "encoding" for k in n.keywords) \
                    and len(n.args) < (1 if name == "read_text" else 2):
                loose.append(f"{f.name}:{n.lineno}")
    assert loose == []


def test_image_with_accents_in_the_path(tmp_path):
    import numpy as np
    path = tmp_path / "mídia com espaço" / "ação.png"
    path.parent.mkdir()
    image = np.random.default_rng(1).integers(0, 255, (20, 30, 3), np.uint8)
    host.write_image(path, image)
    assert (host.read_image(path) == image).all()
    assert host.read_image(tmp_path / "ausente.png") is None


def test_windows_user_folder_does_not_leave_in_a_package(monkeypatch):
    from omnivision import review
    for text in (r"C:\Users\Fulano\vídeos\a.mp4", r"~\AppData\Local\a.mp4", r"\\servidor\pasta\a.mp4"):
        assert "a.mp4" not in review.LOCAL.sub("<caminho>", f"veja {text}")


def test_another_program_called_melt_is_not_taken_for_mlt(monkeypatch):
    monkeypatch.setattr(host, "LINUX", False)
    monkeypatch.setattr(host, "_PLACES", {})
    monkeypatch.setattr(host.shutil, "which", lambda n: sys.executable)
    assert host.find_program("melt") is None and host.find_program("inkscape") == sys.executable


def test_caption_is_measured_with_the_font_that_draws_it(monkeypatch):
    monkeypatch.setattr(host.shutil, "which", lambda n: None)
    monkeypatch.setattr(host, "_font_files", lambda: {"Arial": [(400, "a.ttf"), (700, "ab.ttf")], "Zapf": [(400, "z.ttf")]})
    host.font_file.cache_clear()
    try:
        assert host.render_family("Roboto") == "Arial" and host.font_file("Roboto", 700) == "ab.ttf"
        assert host.render_family("zapf") == "Zapf" and host.font_file("Zapf", 700) == "z.ttf"
    finally:
        host.font_file.cache_clear()
