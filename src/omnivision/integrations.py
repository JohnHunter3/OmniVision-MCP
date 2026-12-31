"""Exportações para edição (EDL, MLT/Kdenlive, Blender, FFmpeg, marcadores) e provedores."""

from __future__ import annotations

import csv
import json
import os
import shlex
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from . import analyze as az
from . import transcribe
from .audio import export_dir
from .core import OmniError, safe_path

FORMATS = ("edl", "mlt", "markers_csv", "ffmpeg_script", "blender_script", "cuts_json", "srt",
           "style_reference")


def _tc(t: float, fps: float) -> str:
    frames = int(round(t * fps))
    base = int(round(fps))
    s, f = divmod(frames, base)
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{f:02d}"


def export_edit(path: str, fmt: str, segments: list[list[float]] | None = None) -> dict:
    """Gera arquivos derivados. `segments` ([[início, fim], ...]) substitui os cortes detectados."""
    if fmt not in FORMATS:
        raise OmniError(f"Formato inválido. Opções: {', '.join(FORMATS)}")
    p = safe_path(path)
    if fmt == "srt":
        return transcribe.export_subtitles(str(p), "srt")
    data = az.analyze(str(p), "deep" if fmt == "style_reference" else "standard")
    res = data["results"]
    meta = res["metadata"]
    duration = meta.get("duration_s", 0.0)
    fps = (meta.get("video") or {}).get("fps_avg") or 30.0
    scenes = [(s["start"], s["end"]) for s in (res.get("scenes") or {}).get("scenes", [])] or [(0.0, duration)]
    if segments:
        try:
            scenes = [(max(0.0, float(a)), min(duration, float(b))) for a, b in segments]
        except (TypeError, ValueError) as exc:
            raise OmniError("segments deve ser uma lista de pares [início, fim] em segundos.") from exc
        if not scenes or any(b <= a for a, b in scenes):
            raise OmniError("Cada segmento precisa ter fim maior que início.")
    out = export_dir(p)
    name = p.name.replace("\n", " ").replace("\r", " ")

    if fmt == "edl":
        lines, rec = [f"TITLE: {p.stem}", "FCM: NON-DROP FRAME", ""], 0.0
        for i, (a, b) in enumerate(scenes, 1):
            lines += [f"{i:03d}  AX       B     C        {_tc(a, fps)} {_tc(b, fps)} "
                      f"{_tc(rec, fps)} {_tc(rec + b - a, fps)}", f"* FROM CLIP NAME: {name}", ""]
            rec += b - a
        target = out / "cuts.edl"
        target.write_text("\n".join(lines), encoding="utf-8")
    elif fmt == "mlt":
        rate = round(fps * 1000)
        entries = "\n".join(f'    <entry producer="src" in="{int(round(a * fps))}" '
                            f'out="{max(int(round(a * fps)), int(round(b * fps)) - 1)}"/>' for a, b in scenes)
        v = meta.get("video") or {}
        target = out / "cuts.mlt"
        target.write_text(f"""<?xml version="1.0" encoding="utf-8"?>
<mlt title={quoteattr(p.stem)} producer="main">
  <profile width="{v.get('width', 1920)}" height="{v.get('height', 1080)}" frame_rate_num="{rate}" frame_rate_den="1000" progressive="1" sample_aspect_num="1" sample_aspect_den="1"/>
  <producer id="src"><property name="resource">{escape(str(p))}</property></producer>
  <playlist id="main">
{entries}
  </playlist>
</mlt>
""", encoding="utf-8")
    elif fmt == "markers_csv":
        target = out / "markers.csv"
        with target.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["start_s", "end_s", "type", "text"])
            for e in data["events"]:
                if e["type"] != "downbeat":
                    text = e["text"]
                    if text[:1] in "=+-@":  # evita fórmula em planilha a partir de texto do vídeo
                        text = "'" + text
                    w.writerow([e["t"], e["end"], e["type"], text])
    elif fmt == "ffmpeg_script":
        lines = ["#!/usr/bin/env bash", "set -euo pipefail", 'out="${1:-clips}"; mkdir -p "$out"']
        for i, (a, b) in enumerate(scenes, 1):
            lines.append(f'ffmpeg -nostdin -ss {a:.3f} -t {b - a:.3f} -i {shlex.quote(str(p))} '
                         f'-c:v libx264 -crf 18 -preset medium -c:a aac -b:a 192k "$out/clip_{i:03d}.mp4"')
        target = out / "cut_clips.sh"
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.chmod(target, 0o700)
    elif fmt == "blender_script":
        target = out / "blender_vse.py"
        target.write_text(f"""# blender --python blender_vse.py  (Blender 4.4+/5.x)
import bpy

SRC = {str(p)!r}
SEGMENTS = {[list(s) for s in scenes]!r}
FPS = {fps!r}

scene = bpy.context.scene
scene.render.fps = round(FPS)
scene.render.fps_base = round(FPS) / FPS
seq = scene.sequence_editor or scene.sequence_editor_create()
frame = 1
for i, (a, b) in enumerate(SEGMENTS):
    for kind, channel in (("movie", 2), ("sound", 1)):
        maker = seq.strips.new_movie if kind == "movie" else seq.strips.new_sound
        try:
            strip = maker(name=f"{{kind}}{{i}}", filepath=SRC, channel=channel, frame_start=frame - round(a * FPS))
        except RuntimeError:
            continue
        strip.frame_final_start = frame
        strip.frame_final_end = frame + round((b - a) * FPS)
    frame += round((b - a) * FPS)
scene.frame_end = max(1, frame - 1)
""", encoding="utf-8")
    elif fmt == "cuts_json":
        target = out / "cuts.json"  # também serve como props para Remotion
        target.write_text(json.dumps({"source": str(p), "fps": fps, "segments": [
            {"from": round(a * fps), "durationInFrames": max(1, round((b - a) * fps)), "start_s": a,
             "end_s": b} for a, b in scenes], "beats_s": (res.get("music") or {}).get("beats_s", [])}, indent=1), encoding="utf-8")
    else:
        summary = az.summarize(data)
        ref = {"source": name, "pacing": summary.get("visual"), "music": summary.get("music"),
               "cuts_on_beats": res.get("edit_sync"), "camera": summary.get("camera"),
               "color": [f["palette"][:4] for f in (res.get("colors") or {}).get("frames", [])],
               "quality": summary.get("quality"), "sounds": summary.get("audio")}
        target = out / "style_reference.json"
        target.write_text(json.dumps(ref, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"format": fmt, "path": str(target), "segments": len(scenes),
            "note": "Arquivo derivado; o original não foi alterado."}


# -------------------------------------------------------------------------------- provedores
def providers() -> list[dict]:
    """Capacidades declaradas. Nada é enviado para a nuvem: não há cliente externo implementado."""
    return [
        {"name": "local", "enabled": True, "images": True, "video_file": True, "raw_audio": "medições",
         "transcription": True, "joint_audio_video": "por linha do tempo"},
        {"name": "cliente MCP (ex.: Claude)", "enabled": True, "images": True, "video_file": False,
         "raw_audio": False, "transcription": "recebe texto", "joint_audio_video": False},
        {"name": "ollama (visão)", "enabled": False, "images": True, "video_file": False,
         "raw_audio": False, "transcription": False, "joint_audio_video": False},
        {"name": "gemini/openai/anthropic (API)", "enabled": False, "implemented": False,
         "note": "Ponto de extensão apenas; nenhum envio externo existe no código."},
    ]


__all__ = ["FORMATS", "Path", "export_edit", "providers"]
