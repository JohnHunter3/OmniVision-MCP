#!/usr/bin/env python3
"""Pilot: find the moment a price is on screen, check it, and deliver a vertical preview, an MP4 and a Kdenlive project.

    python examples/pilot_price.py                          # synthetic fixture, searches R$ 337,30
    python examples/pilot_price.py --find 999,99            # nothing to find: stops without inventing a clip
    python examples/pilot_price.py --video V.mp4 --find 12,50

Uses a temporary studio and cache; the source file is never modified. The exported file is decoded and read again.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

W, H, LENGTH = 1280, 720, 24


def narration(folder: Path, sentence: str) -> Path:
    """The product's own local voice (F1); the robotic espeak-ng only where that model is not installed."""
    from omnivision import models, voice

    if models.path_of("tts-supertonic"):
        return Path(voice.narrate(sentence, voice="F1", language="pt", steps=16)["path"])
    out = folder / "voice.wav"
    subprocess.run(["espeak-ng", "-v", "pt-br", "-s", "140", "-w", str(out), sentence], check=True)
    return out


def fixture(folder: Path) -> Path:
    """Two similar prices on screen and a third value only in the (synthetic) speech."""
    voice = narration(folder, "A entrada é de quatrocentos reais.")

    def text(s: str, a: float, b: float) -> str:
        return (f"drawtext=font='DejaVu Sans':text='{s}':expansion=none:fontsize=64:fontcolor=white:x=(w-tw)/2:y=h*0.45:"
                f"enable='between(t,{a},{b})'")

    video = folder / "tutorial com acentuação.mp4"
    filters = ",".join(["drawtext=font='DejaVu Sans':text='Simulação de parcelas':fontsize=36:fontcolor=0x9fb4d8:x=(w-tw)/2:y=60",
                        text("Parcela R$ 337,80", 3, 6), text("Parcela R$ 337,30", 12, 14.5), text("Obrigado", 18, 21)])
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=0x111932:s={W}x{H}:r=30:d={LENGTH}",
                    "-i", str(voice), "-vf", filters, "-af", "adelay=11500:all=1,apad", "-t", str(LENGTH), "-c:v", "libx264",
                    "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(video)], check=True)
    return video


def exact(value: str, text: str) -> bool:
    """337,30 must not match 1337,30, 337,305 or 337,80."""
    return re.search(rf"(?<![\d.,]){re.escape(value)}(?!\d|[.,]\d)", text) is not None


def produced(result: object, suffix: str) -> Path:
    return Path(re.findall(rf'"([^"]+{re.escape(suffix)})"', json.dumps(result, ensure_ascii=False))[0])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", type=Path)
    ap.add_argument("--find", default="337,30")
    ap.add_argument("--context", type=float, default=2.0, help="seconds kept before and after")
    ap.add_argument("--out", type=Path, help="where to leave the results (default: a new temporary folder)")
    args = ap.parse_args()
    work = (args.out or Path(tempfile.mkdtemp(prefix="omnivision-pilot-"))).resolve()
    work.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("OMNIVISION_STUDIO_DIR", str(work / "studio"))
    os.environ.setdefault("XDG_CACHE_HOME", str(work / "cache"))

    from omnivision import analyze, media, ocr, projects, timeline, workflow

    started = time.monotonic()
    video = args.video.resolve() if args.video else fixture(work)
    before = hashlib.sha256(video.read_bytes()).hexdigest()

    data = analyze.analyze(str(video), "forensic")  # OCR a cada 0,5 s
    found = analyze.search(data["analysis_id"], args.find, types=["texto", "fala"])["hits"]
    on_screen = [h for h in found if h["type"] == "texto" and exact(args.find, h["text"])]
    spoken = [h for h in found if h["type"] == "fala" and exact(args.find, h["text"])]
    if not on_screen:
        where = "Só aparece na fala: " + ", ".join(f"{h['t']:.1f} s" for h in spoken) if spoken else "Nenhuma ocorrência na tela nem na fala."
        print(f"'{args.find}' não encontrado na tela. {where} Nenhum trecho foi criado.")
        return 1
    for i, h in enumerate(on_screen):
        print(f"ocorrência {i + 1}: {h['t']:.2f}–{h.get('end', h['t']):.2f} s, origem tela (OCR): {h['text']!r}, confiança {h.get('confidence', '?')}")

    meta = media.get_metadata(str(video))
    total = meta["duration_s"]
    hit = on_screen[0]
    start = hit["t"]
    end = max(hit.get("end", start), start + 0.5)  # visto numa amostra só: o trecho nunca tem duração nula
    seen = {}
    for label, t in (("antes", max(0.0, start - 1.0)), ("momento", min(total - 0.05, (start + end) / 2)), ("depois", min(total - 0.05, end + 1.0))):
        frame = work / f"quadro_{label}.jpg"
        shutil.copyfile(media.extract_frame(str(video), round(t, 3), 960)["path"], frame)
        seen[label] = str(frame)

    clip_in, clip_out = max(0.0, start - args.context), min(total, end + args.context)
    # o recorte vertical guarda só o centro; se o texto não couber, usa margens desfocadas em vez de cortar
    ratio = meta["video"]["width"] / meta["video"]["height"]
    keep = min(1.0, 9 / 16 / ratio)
    box = hit.get("bbox") or [0, 0, 1, 1]
    fit = "cover" if box[0] >= (1 - keep) / 2 and box[0] + box[2] <= (1 + keep) / 2 else "blur"
    words = [{"w": w["w"], "start": round(w["start"] - clip_in, 3), "end": round(w["end"] - clip_in, 3)}
             for s in (data["results"].get("transcript") or {}).get("segments", []) for w in s.get("words", [])
             if w["start"] >= clip_in and w["end"] <= clip_out]
    tl = timeline.validate({"name": "trecho", "fps": meta["video"].get("fps") or 30, "width": 1080, "height": 1920,
                            "video": [{"id": "c1", "src": str(video), "in": round(clip_in, 3), "out": round(clip_out, 3), "fit": fit}],
                            "captions": {"words": words}})

    project = projects.create_project(f"piloto {int(time.time())}", sources=[str(video)])["project"]
    projects.save_timeline(project, tl, "trecho encontrado pela busca")
    preview_path = produced(workflow.render_preview(project), ".mp4")
    final_path = produced(workflow.render_final(project), ".mp4")
    kdenlive = produced(workflow.export_project(project, ["kdenlive"]), ".kdenlive")

    out_meta = media.get_metadata(str(final_path), full_check=True)
    read_back = ocr.extract_text(str(final_path), round((start + end) / 2 - clip_in, 3))["items"]
    confirmed = any(exact(args.find, i["text"]) for i in read_back)
    melt = None
    if shutil.which("melt"):
        check = work / "melt_check.mp4"
        subprocess.run(["melt", str(kdenlive), "-consumer", f"avformat:{check}", "vcodec=libx264", "acodec=aac"],
                       check=True, capture_output=True, timeout=900)
        melt = media.get_metadata(str(check))["duration_s"]

    expected = clip_out - clip_in
    report = {"found": args.find, "occurrences": len(on_screen), "spoken": len(spoken), "clip": [round(clip_in, 2), round(clip_out, 2)],
              "fit": fit, "caption_words": len(words), "frames": seen, "preview": str(preview_path), "final": str(final_path),
              "kdenlive": str(kdenlive), "final_size": [out_meta["video"]["width"], out_meta["video"]["height"]],
              "final_duration_s": out_meta["duration_s"], "expected_duration_s": round(expected, 2),
              "integrity_ok": out_meta["integrity"]["ok"], "has_audio": bool(out_meta.get("audio_tracks")),
              "text_confirmed_in_final": confirmed, "melt_duration_s": melt,
              "source_unchanged": hashlib.sha256(video.read_bytes()).hexdigest() == before,
              "seconds_to_done": round(time.monotonic() - started, 1)}
    print(json.dumps(report, ensure_ascii=False, indent=1))
    ok = confirmed and report["integrity_ok"] and report["source_unchanged"] and abs(out_meta["duration_s"] - expected) < 0.2
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
