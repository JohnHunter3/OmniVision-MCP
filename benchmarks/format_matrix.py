"""Mesma montagem em seis resoluções: render em CPU, render em NVENC e projeto do Kdenlive renderizado pelo melt.

Confere resolução, quadros, fps, cor marcada, duração de som e imagem, e compara a imagem com SSIM e VMAF. O que falta na
máquina aparece como "indisponivel", nunca como aprovado. Uso: `python benchmarks/format_matrix.py [--out arquivo.json]`.
Não abre a interface de nenhum editor.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# tons naturais em movimento, com formas nítidas. Numa carta de cores 100% saturadas (testsrc2) o fundo desfocado do Kdenlive
# fica com SSIM perto de 0,7: o escurecimento soma no render e multiplica no MLT. Em imagem comum a diferença não aparece.
SOURCE = ("gradients=s=1280x720:r=30:d=4:speed=0.05:seed=3:n=4:c0=0x2a6f7f:c1=0xe0b080:c2=0x405030:c3=0xb0c4d0,"
          "drawbox=x=200:y=200:w=260:h=180:color=0xb03a2e:t=fill,drawbox=x=700:y=120:w=300:h=400:color=0x22384f:t=20,drawgrid=w=160:h=160:t=2:c=white@0.4")
SIZES = [(1920, 1080), (1080, 1920), (1080, 1080), (1080, 1350), (1280, 720), (540, 960)]


def probe(path: Path) -> dict:
    data = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_streams", "-of", "json", str(path)],
                                     capture_output=True, check=True).stdout)["streams"]
    v, a = next(s for s in data if s["codec_type"] == "video"), next((s for s in data if s["codec_type"] == "audio"), None)
    return {"size": (v["width"], v["height"]), "frames": int(v["nb_read_packets"]), "fps": v["r_frame_rate"], "color": v.get("color_space"),
            "av_gap_s": round(abs(float(v["duration"]) - float(a["duration"])), 3) if a else None}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="omnivision-formatos-") as tmp:
        root = Path(tmp)
        os.environ |= {"XDG_DATA_HOME": str(root / "d"), "XDG_CACHE_HOME": str(root / "c"), "OMNIVISION_ALLOWED_DIRS": str(root)}
        from omnivision import core, kdenlive, quality, render, timeline
        src = root / "fonte.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", SOURCE, "-f", "lavfi", "-i", "sine=440:d=4",
                        "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(src)], check=True)
        exports = core.config().exports_dir
        exports.mkdir(parents=True, exist_ok=True)
        rows, ok = {}, True
        for w, h in SIZES:
            tl = timeline.validate({"width": w, "height": h, "fps": 30, "video": [
                {"src": str(src), "in": 0, "out": 1, "fit": "cover", "focus": [0.3, 0.5]},
                {"src": str(src), "in": 1.5, "out": 2.7, "fit": "blur", "transition": {"type": "dissolve", "duration": 0.2}}]})
            name, frames, row = f"{w}x{h}", 60, {}
            outs = {}
            for kind, cpu in (("cpu", True), ("nvenc", False)):
                made = render.render(tl, exports / f"{name}_{kind}.mp4", quality="final", force_cpu=cpu)
                if kind == "nvenc" and "nvenc" not in made["encoder"]:
                    row[kind] = "indisponivel"
                    continue
                outs[kind] = Path(made["path"])
            if shutil.which("melt"):
                project, out = exports / f"{name}.kdenlive", exports / f"{name}_kdenlive.mp4"
                kdenlive.to_kdenlive(tl, project)
                subprocess.run(["melt", str(project), "-consumer", f"avformat:{out}", "vcodec=libx264", "crf=12", "acodec=aac"], check=True,
                               capture_output=True, env=os.environ | {"QT_QPA_PLATFORM": "offscreen", "DISPLAY": ":0"})
                outs["kdenlive"] = out
            else:
                row["kdenlive"] = "indisponivel"
            for kind, path in outs.items():
                p = probe(path)
                good = p["size"] == (w, h) and p["frames"] == frames and p["fps"] == "30/1" and p["color"] == "bt709" and (p["av_gap_s"] or 0) <= 0.05
                row[kind] = p | {"ok": good} | (quality.fidelity(str(outs["cpu"]), str(path)) if kind != "cpu" else {})
                limit = 0.97 if kind == "nvenc" else 0.93
                if not good or row[kind].get("ssim", 1) < limit:
                    ok = row[kind]["ok"] = False
            rows[name] = row
            print(name, {k: v if isinstance(v, str) else {x: v.get(x) for x in ("ok", "frames", "av_gap_s", "ssim", "vmaf")} for k, v in row.items()},
                  file=sys.stderr, flush=True)
    text = json.dumps({"ok": ok, "formatos": rows}, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
