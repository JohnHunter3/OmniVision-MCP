"""Registro central de capacidades. `found` = instalado; `working` só após um teste real (run_diagnostics)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import __version__, host
from .core import Config, OmniError, config, gpu_info, report, run, write_atomic

FLATPAKS = {"natron": "fr.natron.Natron", "material-maker": "io.github.RodZill4.Material-Maker"}
PROGRAMS = {
    "ffmpeg": ("render, análise e conversão", True), "ffprobe": ("metadados", True), "whisper-cli": ("transcrição", False),
    "blender": ("cenas 3D e motion graphics", False), "reaper": ("projetos musicais", False), "melt": ("projetos MLT/Kdenlive", False),
    "kdenlive": ("edição manual dos projetos exportados", False), "krita": ("design em camadas", False), "inkscape": ("SVG → PNG/PDF", False),
    "magick": ("imagens", False), "node": ("Remotion", False), "hunspell": ("ortografia", False), "sox": ("áudio", False), "fluidsynth": ("prévia MIDI", False),
    "natron": ("composição", False), "material-maker": ("texturas", False), "davinci-resolve": ("edição profissional", False), "espeak-ng": ("voz de reserva", False)}


def _file() -> Path:
    return config().data_dir / "diagnostics.json"


def blender_path() -> str | None:
    version = lambda p: [int(x) for x in re.findall(r"\d+", p.parent.name)]
    found = sorted(Path("/opt").glob("blender-*/blender"), key=version, reverse=True)
    return str(found[0]) if found else shutil.which("blender")


def _signature(name: str) -> list:
    """Muda quando muda a versão, o programa ou o estúdio: uma prova antiga deixa de valer."""
    def stamp(path) -> list:
        try:
            st = Path(path).stat()
            return [str(path), st.st_mtime_ns, st.st_ctime_ns, st.st_mode]
        except (OSError, TypeError):
            return [str(path), 0]
    sig = [__version__, stamp(program(name)) if name in PROGRAMS else None]
    if name in ("reaper", "sonora"):
        sig += [stamp(config().sonora_dir / "sonora"), str(config().music_studio_dir)]
    return sig


def _stored() -> dict:
    try:
        data = json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and "ok" in v} if isinstance(data, dict) else {}


def _tested() -> dict:
    """Só as provas feitas neste ambiente."""
    return {k: v for k, v in _stored().items() if v.get("for") == _signature(k)}


def program(name: str) -> str | None:
    if name == "blender":
        return blender_path()
    if name in FLATPAKS:
        for base in (Path("/var/lib/flatpak"), Path.home() / ".local/share/flatpak"):
            if (base / "app" / FLATPAKS[name]).is_dir():
                return f"flatpak:{FLATPAKS[name]}"
        return None
    if name == "davinci-resolve":
        return next((p for p in ("/opt/resolve/bin/resolve",) if Path(p).is_file()), None)
    return shutil.which(name)


# ------------------------------------------------------------------------------ testes reais
def _t_ffmpeg(d: Path) -> str:
    run([shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x120:d=0.5:r=10", "-f", "lavfi", "-i", "sine=d=0.5",
         "-c:v", "libx264", "-c:a", "aac", str(d / "a.mp4")], timeout=60)
    n = run([shutil.which("ffprobe"), "-v", "error", "-count_frames", "-select_streams", "v", "-show_entries", "stream=nb_read_frames",
             "-of", "csv=p=0", str(d / "a.mp4")]).stdout.decode().strip().strip(",")
    if n != "5":
        raise OmniError(f"esperava 5 quadros, leu {n}")
    return "codificou e leu 5 quadros H.264/AAC"


def _t_nvenc(d: Path) -> str:
    run([shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=320x240:d=0.5:r=10", "-c:v", "h264_nvenc", str(d / "n.mp4")], timeout=60)
    return "codificou em h264_nvenc"


def _t_blender(d: Path) -> str:
    out = d / "b.json"
    (d / "b.py").write_text("import bpy,json,sys\njson.dump({'v':bpy.app.version_string,'o':len(bpy.data.objects)},open(sys.argv[-1],'w'))\n")
    run([blender_path(), "-b", "--factory-startup", "--python-exit-code", "3", "-P", str(d / "b.py"), "--", str(out)], timeout=90)
    return "executou script em " + json.loads(out.read_text())["v"]


def _t_melt(d: Path) -> str:
    run([shutil.which("melt"), "color:red", "out=9", "-consumer", f"avformat:{d / 'm.mp4'}", "vcodec=libx264", "an=1"], timeout=60)
    if not (d / "m.mp4").stat().st_size:
        raise OmniError("render vazio")
    return "renderizou 10 quadros"


def _t_inkscape(d: Path) -> str:
    (d / "i.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><rect width="20" height="20" fill="red"/></svg>')
    run([shutil.which("inkscape"), str(d / "i.svg"), "-o", str(d / "i.png")], timeout=60)
    return "converteu SVG em PNG" if (d / "i.png").stat().st_size else ""


def _t_otio(d: Path) -> str:
    import opentimelineio as otio
    t = otio.schema.Timeline("t")
    otio.adapters.write_to_file(t, str(d / "t.otio"))
    return "gravou e leu .otio" if otio.adapters.read_from_file(str(d / "t.otio")).name == "t" else ""


def _t_clip(d: Path) -> str:
    import numpy as np
    from .semantics import embed_images, embed_text
    red, blue = (np.full((64, 64, 3), c, np.uint8) for c in ((0, 0, 255), (255, 0, 0)))
    v, q = embed_images([red, blue]), embed_text("a plain red image")
    if v[0] @ q <= v[1] @ q:
        raise OmniError("o modelo não distinguiu as cores")
    return "distinguiu imagens por texto"


def _t_db(_: Path) -> str:
    from .store import db
    with db() as con:
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise OmniError("banco corrompido")
    return "banco íntegro"


def _t_reaper(d: Path) -> str:
    from .music_studio import inspect_reaper
    f = d / "teste.rpp"
    f.write_text('<REAPER_PROJECT 0.1 "7.0" 0\n  TEMPO 120 4 4\n  <TRACK\n    NAME Teste\n  >\n>\n')
    names = [t["nome"] for t in inspect_reaper(str(f))["tracks"]]
    if "Teste" not in names:
        raise OmniError(f"faixa não encontrada: {names}")
    return "abriu um projeto e leu as faixas"


def _t_sonora(_: Path) -> str:
    from .music_studio import _ask
    return f"ponte respondeu com {len(_ask('genres', 90)['with_recipe'])} gêneros"


def _t_narration(_: Path) -> str:
    from .voice import narrate
    r = narrate("Teste de voz.")
    Path(r["path"]).unlink(missing_ok=True)
    if not 0.4 < r["duration_s"] < 5:
        raise OmniError(f"duração estranha: {r['duration_s']} s")
    return f"sintetizou {r['duration_s']:.1f} s de fala"


def _t_remotion(_: Path) -> str:
    from .external import render_remotion
    r = render_remotion("title_card", {"title": "Teste"}, duration=1, size=(320, 320), still=0.5)
    Path(r["path"]).unlink(missing_ok=True)
    return f"renderizou um quadro em {r['seconds']:.0f} s"


def _t_natron(d: Path) -> str:
    from .external import compose_natron
    run([shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=64x64", "-frames:v", "1", str(d / "f.png")], timeout=30)
    r = compose_natron(str(d / "f.png"), duration=0.1, fmt="png")
    made = [Path(str(v)) for v in (r.get("path"), r.get("project_file"), r.get("ntp")) if v]
    for p in made:
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    return "compôs e renderizou um quadro"


def _t_version(name: str, *args: str):
    def test(_: Path) -> str:
        r = run([shutil.which(name), *args], timeout=30, check=False)
        return ((r.stdout or r.stderr).decode(errors="replace").strip().splitlines() or ["respondeu"])[0][:80]
    return test


TESTS = {"ffmpeg": _t_ffmpeg, "nvenc": _t_nvenc, "blender": _t_blender, "melt": _t_melt, "inkscape": _t_inkscape, "opentimelineio": _t_otio,
         "semantic": _t_clip, "database": _t_db, "magick": _t_version("magick", "-version"), "node": _t_version("node", "--version"),
         "sonora": _t_sonora, "reaper": _t_reaper, "narration": _t_narration, "remotion": _t_remotion, "natron": _t_natron,
         "hunspell": _t_version("hunspell", "-v"), "sox": _t_version("sox", "--version"), "krita": _t_version("krita", "--version")}


def _blocked(name: str) -> str:
    """Por que um teste não pode rodar aqui (vazio = pode)."""
    from .music_studio import FIX, sonora_problem
    if name in PROGRAMS and not program(name):
        return f"{name} não encontrado"
    if name in ("sonora", "reaper") and (problem := sonora_problem()):
        return f"{problem} (SONORA): {FIX['sonora']}"
    if name == "nvenc" and not gpu_info():
        return "sem GPU NVIDIA"
    return ""


def run_diagnostics(only: list[str] | None = None) -> dict:
    """Testa de verdade cada integração (codifica, abre, converte) e guarda o resultado."""
    results = _stored()
    names = only or list(TESTS)
    if bad := [n for n in names if n not in TESTS]:
        raise OmniError(f"Testes desconhecidos: {', '.join(bad)}. Opções: {', '.join(TESTS)}")
    skipped: dict[str, str] = {}
    for i, n in enumerate(names):
        report(i / len(names), n)
        if reason := _blocked(n):
            skipped[n] = reason
            results.pop(n, None)
            continue
        t0, scope = time.monotonic(), ""
        config().cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=config().cache_dir) as tmp:
            try:
                ok, detail = True, TESTS[n](Path(tmp))
            except (OmniError, OSError, ValueError, ImportError, subprocess.SubprocessError) as exc:
                ok, detail = False, str(exc).replace(str(Path.home()), "~")[:200]
                if n == "sonora":  # ponte inteira fora, ou só a ação testada respondeu errado
                    scope = "bridge" if getattr(exc, "bridge", True) else "action"
        results[n] = {"ok": ok, "detail": detail, "seconds": round(time.monotonic() - t0, 2), "at": time.strftime("%Y-%m-%d %H:%M"), "for": _signature(n), **({"scope": scope} if scope else {})}
    write_atomic(_file(), json.dumps(results, ensure_ascii=False, indent=1))
    ran = {n: {k: v for k, v in results[n].items() if k != "for"} for n in names if n in results}
    # pedir um teste específico que não pode rodar não é sucesso; no diagnóstico geral, opcional ausente não reprova
    return {"ok": all(r["ok"] for r in ran.values()) and not (only and skipped), "results": ran, "missing": list(skipped), "skipped": skipped}


def operations_status() -> dict:
    """Situação de cada operação musical: unavailable, failed, working (testada) ou available (dependências presentes)."""
    from .music_studio import NEEDS, available, how_to_fix, missing
    tested = _tested()
    sonora, reaper = tested.get("sonora"), tested.get("reaper")
    bridge_down = bool(sonora and not sonora["ok"] and sonora.get("scope") != "action")
    exercised = {"list_genres": sonora, "inspect_reaper": reaper}  # o que cada teste de fato executa
    out = {}
    for name, needs in NEEDS.items():
        if gone := missing(name):
            out[name] = {"status": "unavailable", "missing": gone, "fix": how_to_fix(gone)}
            continue
        broken = sonora if bridge_down and "sonora" in needs else reaper if "reaper" in needs and reaper and not reaper["ok"] else None
        if broken:
            out[name] = {"status": "failed", "missing": [], "fix": f"integração via SONORA falhou: {broken['detail']}"}
            continue
        own = exercised.get(name)
        out[name] = {"status": "working" if own and own["ok"] else "available"}
        if name in ("list_genres", "genre_profile", "generate_midi") and sonora and not sonora["ok"] and available():
            out[name]["note"] = "o teste do SONORA falhou; se ele falhar no uso, responde o compositor do OmniVision"
    return out


def _summary(operations: dict, names: list[str]) -> str | dict:
    """Uma linha para várias operações, derivada exatamente dos mesmos requisitos."""
    bad = [n for n in names if operations[n]["status"] in ("unavailable", "failed")]
    if not bad:
        return "working" if all(operations[n]["status"] == "working" for n in names) else "available"
    gone = sorted({c for n in bad for c in operations[n]["missing"]})
    reason = f"falta: {', '.join(gone)}" if gone else operations[bad[0]]["fix"]
    return {"status": "unavailable" if len(bad) == len(names) else "partial", "reason": f"{reason} ({len(bad)} de {len(names)} operações)"}


def _creation_music(operations: dict) -> str | dict:
    from .music_studio import STUDIO_OPS
    bad = {n: operations[n] for n in STUDIO_OPS if operations[n]["status"] in ("unavailable", "failed")}
    if not bad:
        return "working" if all(operations[n]["status"] == "working" for n in STUDIO_OPS) else "available"
    return {"status": "partial", "reason": f"gêneros e MIDI disponíveis; {len(bad)} operações de estúdio não. {next(iter(bad.values()))['fix']}"}


def list_integrations() -> dict:
    """Programas externos: caminho, uso e situação (working|failed|found|unavailable)."""
    tested = _tested()
    out = {}
    for name, (use, _) in PROGRAMS.items():
        path = program(name)
        t = tested.get(name)
        if name == "reaper":  # o programa encontrado e a integração pelo SONORA são coisas diferentes
            out[name] = {"status": "found" if path else "unavailable", "use": use, **({"path": path} if path else {}),
                         "integration": "unavailable" if _blocked("reaper") else "untested" if not t else "working" if t["ok"] else "failed",
                         **({"detail": t["detail"]} if t else {})}
            continue
        status = "unavailable" if not path else "found" if not t else "working" if t["ok"] else "failed"
        out[name] = {"status": status, "use": use, **({"path": path} if path else {}), **({"tested": t["at"], "detail": t["detail"]} if t and path else {})}
    return out


def get_capabilities(area: str = "", details: bool = False) -> dict:
    """O que funciona nesta máquina, por área: working, partial, unavailable e o motivo."""
    from . import models
    from .music_studio import NEEDS, available
    prog = {n: bool(program(n)) for n in PROGRAMS}
    have = {m["name"]: m["installed"] for m in models.status()}
    tested = _tested()
    lib = lambda n: importlib.util.find_spec(n) is not None
    gpu = gpu_info()
    clip = all(have.get(n) for n in ("clip-vision", "clip-text", "clip-tokenizer")) and lib("tokenizers")
    speech = prog["whisper-cli"] and any(v for k, v in have.items() if k.startswith("whisper"))
    operations = operations_status()
    from .external import natron_available, remotion_available
    table = {
        "analysis": {"video": (prog["ffmpeg"] and prog["ffprobe"], "ffmpeg e ffprobe"), "objects": (have.get("yolox-s"), "modelo yolox-s"), "ocr": (lib("rapidocr"), "rapidocr"),
                     "speech": (speech, "whisper-cli e modelo"), "music": (lib("librosa"), "librosa"), "editing_style": (prog["ffmpeg"], ""),
                     "color_grade": (True, ""), "typography": (lib("rapidocr"), "rapidocr"), "sound_design": (True, ""),
                     "semantic_search": (clip, "modelos clip-*"), "people": (have.get("face-yunet") and have.get("pose-movenet"), "face-yunet e pose-movenet"),
                     "segmentation": (have.get("segment-u2netp"), "segment-u2netp"), "stems": (have.get("demucs"), "models install demucs")},
        "creation": {"timeline_render": (prog["ffmpeg"], ""), "captions": (prog["ffmpeg"], ""), "sfx": (True, ""), "design": (prog["inkscape"], "inkscape"), "design_layers": (prog["krita"], "krita"),
                     "blender": (prog["blender"], "blender"), "music": (True, ""),
                     "remotion": (remotion_available(), "node, projeto Remotion local e Chromium"), "natron": (natron_available(), "Natron (Flatpak)"),
                     "narration": (have.get("tts-supertonic") and lib("sherpa_onnx"), "models install tts-supertonic"),
                     "voice_cleanup": (have.get("speech-denoiser") and lib("sherpa_onnx"), "models install speech-denoiser (sem ele usa filtro espectral)")},
        "export": {"otio": (lib("opentimelineio"), "opentimelineio"), "edl": (True, ""), "mlt": (True, ""), "kdenlive": (True, ""),
                   "blender_vse": (prog["blender"], "blender"), "davinci": (True, "")},
        "system": {"memory": (True, ""), "library": (True, ""), "jobs": (True, ""), "quality": (prog["ffmpeg"], ""), "gpu_encode": (bool(gpu), "GPU NVIDIA")}}
    proof = {"timeline_render": "ffmpeg", "video": "ffmpeg", "blender": "blender", "blender_vse": "blender", "mlt": "melt", "kdenlive": "melt", "otio": "opentimelineio",
             "gpu_encode": "nvenc", "semantic_search": "semantic", "design": "inkscape", "design_layers": "krita", "memory": "database", "remotion": "remotion", "natron": "natron", "narration": "narration"}
    out: dict = {}
    for group, items in table.items():
        if area and group != area:
            continue
        out[group] = {}
        for name, (ok, need) in items.items():
            t = tested.get(proof.get(name, ""))
            state = "unavailable" if not ok else "partial" if t and not t["ok"] else "working" if t else "available"
            out[group][name] = state if ok and state != "partial" else {"status": state, "reason": t["detail"] if ok else f"falta: {need}"}
            if (group, name) == ("creation", "music"):
                out[group][name] = _creation_music(operations)
            elif (group, name) == ("analysis", "music"):
                out[group][name] = _summary(operations, [n for n, needs in NEEDS.items() if "sonora" not in needs and needs])
    if area and not out:
        raise OmniError(f"Área deve ser uma de: {', '.join(table)}")
    extra: dict = {"operations": operations} if details else {}
    if config().music_studio_dir != Config().music_studio_dir and available():
        extra["warnings"] = ["O SONORA atual lê ~/Music/Production direto e ignora `music_studio_dir`."]
    return extra | {"product": "OmniVision Unified", "version": __version__, "capabilities": out, "partial_notes": {
        "remotion": "três modelos prontos, sem áudio", "natron": "grafo fixo: fundo, frente, chroma key, correção, desfoque e transformação; só CPU",
        "davinci": "entrega timeline, mídia convertida e script; o usuário roda o script no Console do Resolve (a edição gratuita não aceita controle externo)",
        "narration": "vozes prontas, sem clonagem", "people": "expressão é aparência, não emoção"},
        "hint": "`available` = instalado e sem teste; rode run_diagnostics para confirmar. details=true mostra cada operação musical." if not tested else ""}


def list_plugins() -> dict:
    """Plugins de áudio encontrados nas pastas padrão, por formato."""
    out = {}
    for fmt, ext in (("lv2", "*.lv2"), ("vst", "*.so"), ("vst3", "*.vst3"), ("clap", "*.clap")):
        dirs = [Path.home() / f".{fmt}", Path("/usr/lib") / fmt, Path("/usr/local/lib") / fmt]
        found = {p.stem for d in dirs if d.is_dir() for p in (d.rglob(ext) if fmt == "vst" else d.glob(ext)) if os.access(p, os.R_OK)}
        out[fmt] = {"count": len(found), "names": sorted(found)[:60]}
    js = host.user_config("REAPER") / "Effects"
    out["jsfx"] = {"count": sum(1 for p in js.rglob("*") if p.is_file() and p.suffix in ("", ".jsfx")) if js.is_dir() else 0}
    return out
