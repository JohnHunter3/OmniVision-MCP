"""Entrega para o DaVinci Resolve: timeline OTIO, mídia em DNxHR/PCM e um script que monta o projeto lá dentro.

A edição gratuita não aceita controle externo (só a Studio) e, no Linux, não garante H.264/AAC. Por isso os trechos
usados são convertidos e o script é executado pelo próprio usuário no Console do Resolve.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

from . import captions
from .core import IMAGE_EXT, OmniError, ffmpeg_input, heavy_slot, report, run, safe_path, tool, write_atomic
from .media import get_metadata
from .timeline import to_otio, validate

HANDLE = 1.0  # sobra em cada ponta, para aparar o corte dentro do Resolve
SCRIPT = '''# Gerado pelo OmniVision. No DaVinci Resolve: Workspace > Console > Py3 e cole:
#   exec(open({me!r}).read())
import json
D = json.loads({data!r})
manager = resolve.GetProjectManager()
name, n = D["name"], 2
project = manager.CreateProject(name)
while not project and n < 50:  # nunca reaproveita nem altera um projeto existente
    project, n = manager.CreateProject(f"{{D['name']}} {{n}}"), n + 1
if not project:
    raise RuntimeError("Não consegui criar o projeto.")
for key, value in D["settings"].items():
    project.SetSetting(key, str(value))
pool = project.GetMediaPool()
clips = pool.ImportMedia([{{"FilePath": p}} for p in D["media"]]) or []
timeline = pool.ImportTimelineFromFile(D["otio"], {{"timelineName": D["name"], "importSourceClips": False}})
if not timeline:
    raise RuntimeError("O Resolve recusou a timeline: " + D["otio"])
for m in D["markers"]:
    timeline.AddMarker(m["frame"], "Blue", m["name"] or "marca", "", 1)
print(f"OmniVision: {{len(clips)}} mídias e a timeline '{{D['name']}}' prontas. Legendas: importe", D["srt"] or "(sem legendas)")
'''


def _used(tl: dict) -> dict[str, list[float]]:
    """Trecho usado de cada mídia, com sobra."""
    spans: dict[str, list[float]] = {}
    for c in [*tl["video"], *tl["overlays"], *tl["audio"]]:
        if c["src"].startswith("color:") or get_metadata(c["src"])["type"] == "image":
            continue
        total = get_metadata(c["src"])["duration_s"]
        a, b = max(0.0, c["in"] - HANDLE), min(total, c["out"] + HANDLE)
        s = spans.setdefault(c["src"], [a, b])
        s[0], s[1] = min(s[0], a), max(s[1], b)
    return spans


def export(tl: dict, folder: Path, name: str) -> dict:
    """Grava a pasta de entrega e devolve os caminhos. A timeline e as mídias originais não mudam."""
    tl, spans = copy.deepcopy(tl), _used(tl)
    pixels = max(1, tl["width"] * tl["height"]) / (1920 * 1080)
    need = sum(b - a for a, b in spans.values()) * 20e6 * max(1.0, pixels)
    if shutil.disk_usage(folder.parent).free < need + 3e9:
        raise OmniError(f"Espaço insuficiente para converter a mídia (cerca de {need / 1e9:.1f} GB).")
    media = folder / "media"
    media.mkdir(parents=True)
    made: dict[str, Path] = {}
    with heavy_slot():
        for i, (src, (a, b)) in enumerate(spans.items()):
            report(i / len(spans), f"convertendo {Path(src).name}")
            meta = get_metadata(src)
            video = meta["type"] == "video"
            out = media / f"{i + 1:02d}_{Path(src).stem[:60]}{'.mov' if video else '.wav'}"
            codec = ["-c:v", "dnxhd", "-profile:v", "dnxhr_sq", "-pix_fmt", "yuv422p"] if video else ["-vn"]
            run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", "-ss", f"{a:.4f}", "-t", f"{b - a:.4f}", *ffmpeg_input(Path(src)), *codec,
                 "-c:a", "pcm_s16le", "-ar", "48000", str(out)], timeout=3600)
            made[src] = out
    stills = dict.fromkeys(c["src"] for c in [*tl["video"], *tl["overlays"]] if Path(c["src"]).suffix.lower() in IMAGE_EXT)
    for i, src in enumerate(stills, len(made) + 1):  # imagens vão junto: a pasta se basta
        stills[src] = media / f"{i:02d}_{Path(src).stem[:60]}{Path(src).suffix.lower()}"
        shutil.copy2(safe_path(src), stills[src])
    for c in [*tl["video"], *tl["overlays"], *tl["audio"]]:
        if c["src"] in made:
            shift, total = spans[c["src"]][0], get_metadata(str(made[c["src"]]), True)["duration_s"]
            c["src"], c["in"], c["out"] = str(made[c["src"]]), round(c["in"] - shift, 4), round(min(total, c["out"] - shift), 4)
    for c in [*tl["video"], *tl["overlays"]]:
        if c["src"] in stills:
            c["src"] = str(stills[c["src"]])
    tl = validate(tl)
    otio = folder / "timeline.otio"
    to_otio(tl, otio)
    srt = folder / "legendas.srt"
    if tl["captions"]["words"]:
        write_atomic(srt, captions.render(tl["captions"]["words"], "srt", tl["width"], tl["height"], tl["captions"]["style"]))
    data = {"name": name, "otio": str(otio), "media": [str(p) for p in [*made.values(), *stills.values()]], "srt": str(srt) if srt.exists() else "",
            "settings": {"timelineResolutionWidth": tl["width"], "timelineResolutionHeight": tl["height"], "timelineFrameRate": f"{tl['fps']:g}"},
            "markers": [{"frame": round(m["t"] * tl["fps"]), "name": m["name"]} for m in tl["markers"]]}
    script = folder / "montar_no_resolve.py"
    write_atomic(script, SCRIPT.format(me=str(script), data=json.dumps(data, ensure_ascii=False)))
    return {"folder": str(folder), "script": str(script), "otio": str(otio), "media": len(made) + len(stills),
            "console": f"exec(open({str(script)!r}).read())"}
