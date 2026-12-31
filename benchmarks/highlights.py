#!/usr/bin/env python3
"""Highlights: sessões sintéticas com gabarito, placar pelos critérios fixados e custo por hora de mídia.

    python benchmarks/highlights.py                    # fixtures de desenvolvimento e retida
    python benchmarks/highlights.py --long 120         # também 120 min em repetição (custo e memória)

Tudo é sintético (quadros e tons gerados aqui). Não mede captura ao vivo nem OBS.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

RATE = 16000
# Critérios fixados antes de ajustar o detector: achar >= 10 de 12 eventos, todos os marcadores,
# nenhum trecho sem evento (pico de áudio sozinho ou repetição) e trechos sem sobreposição.
MIN_FOUND = 10

# instante, tipo, semente da imagem. av = imagem e som; v = só imagem; m = só marcador; peak = só som
DEV = [(2.0, "av", 1), (23, "av", 2), (44, "v", 3), (65, "av", 4), (86, "m", 0), (107, "av", 5), (128, "av", 6),
       (149, "v", 7), (170, "av", 8), (191, "m", 0), (212, "av", 9), (233, "av", 2), (257, "av", 10),
       (13, "peak", 0), (97, "peak", 0), (245, "peak", 0)]
DEV_SECONDS, DEV_REPLAYS = 259.0, [233.0]          # o último evento fica a 2 s do fim
HELD = [(5.0, "v", 21), (11.0, "av", 22), (37, "av", 23), (58, "m", 0), (83, "av", 24), (101, "av", 25),
        (126, "v", 26), (150, "av", 23), (171, "av", 27), (199, "av", 28), (222, "m", 0), (246, "av", 29),
        (271, "av", 30), (24, "peak", 0), (137, "peak", 0), (185, "peak", 0), (259, "peak", 0)]
HELD_SECONDS, HELD_REPLAYS = 272.5, [150.0]


def build(path: Path, plan: list, seconds: float, replays: list, size=(320, 180), fps=10, tone=880.0) -> dict:
    """Grava o vídeo e devolve o gabarito (eventos únicos, marcadores, picos e repetições)."""
    w, h = size
    wav = path.with_suffix(".wav")
    audio = np.random.default_rng(0).standard_normal(int(seconds * RATE)).astype(np.float32) * 0.003
    for t, kind, seed in plan:
        if kind in ("av", "peak"):
            a, n = int(t * RATE), min(int(0.6 * RATE), len(audio) - int(t * RATE))
            freq = tone if kind == "peak" else 220 + 60 * (seed % 9)
            audio[a:a + n] += (0.5 * np.sin(2 * np.pi * freq * np.arange(n) / RATE)).astype(np.float32)
    with wave.open(str(wav), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(RATE)
        fh.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    cards = {(t, s): np.random.default_rng(s).integers(0, 255, (9, 16), np.uint8).repeat(h // 9, 0).repeat(w // 16, 1)
             for t, k, s in plan if k in ("av", "v")}
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", str(fps),
           "-i", "pipe:0", "-i", str(wav), "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-shortest", str(path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(int(seconds * fps)):
        t = i / fps
        frame = np.full((h, w), 40, np.uint8)
        x = int(t * 7) % (w - 20)
        frame[h - 30:h - 10, x:x + 20] = 120       # movimento contínuo: distração visual
        for (at, _), card in cards.items():
            if at - 1e-6 <= t < at + 1.5:
                frame[:card.shape[0], :card.shape[1]] = card
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    if proc.wait():
        raise RuntimeError("ffmpeg falhou ao gerar a fixture")
    wav.unlink()
    return {"events": [t for t, k, _ in plan if k != "peak" and t not in replays],
            "markers": [t for t, k, _ in plan if k == "m"],
            "peaks": [t for t, k, _ in plan if k == "peak"], "replays": replays}


def score(result: dict, truth: dict, seconds: float) -> dict:
    clips = result["highlights"]
    inside = lambda t: any(c["in"] <= t <= c["out"] and any(abs(w["t"] - t) <= 0.75 and w["type"] != "audio"
                                                            for w in c["why"]) for c in clips)
    real = truth["events"]
    empty = [c for c in clips if not any(c["in"] <= t <= c["out"] for t in real)]
    spans = sorted((c["in"], c["out"]) for c in clips)
    return {"found": sum(map(inside, real)), "events": len(real),
            "markers": sum(map(inside, truth["markers"])), "markers_total": len(truth["markers"]),
            "clips": len(clips), "false_clips": len(empty),
            "false_per_hour": round(len(empty) / seconds * 3600, 1),
            "replays_repeated": sum(map(inside, truth["replays"])),
            "overlaps": sum(a[1] > b[0] + 1e-6 for a, b in zip(spans, spans[1:]))}


def passed(s: dict) -> bool:
    return (s["found"] >= min(MIN_FOUND, s["events"]) and s["markers"] == s["markers_total"]
            and not (s["false_clips"] or s["replays_repeated"] or s["overlaps"]))


def _measure(path: str, markers: list) -> dict:
    """Roda num processo novo para a memória de pico ser só desta chamada."""
    code = ("import json,resource,sys\nfrom omnivision import ops\n"
            "r=ops.run('find_highlights',{'path':sys.argv[1],'markers':json.loads(sys.argv[2])})\n"
            "kb=lambda w:round(resource.getrusage(w).ru_maxrss/1024)\n"
            "print(json.dumps({'cost':r['cost'],'clips':len(r['highlights']),"
            "'peak_rss_mb':kb(resource.RUSAGE_SELF),'peak_ffmpeg_rss_mb':kb(resource.RUSAGE_CHILDREN)}))")
    with tempfile.TemporaryDirectory(prefix="omni-hl-cache-") as cache:  # sem cache: mede a análise de verdade
        out = subprocess.run([sys.executable, "-c", code, path, json.dumps(markers)], capture_output=True, text=True,
                             check=True, env=os.environ | {"XDG_CACHE_HOME": cache}, encoding="utf-8")
    return json.loads(out.stdout.splitlines()[-1])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--long", type=int, default=0, metavar="MIN", help="sessão longa em repetição (minutos)")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="omni-hl-") as tmp:
        root = Path(tmp)
        for var, sub in (("XDG_CACHE_HOME", "cache"), ("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config"),
                         ("OMNIVISION_STUDIO_DIR", "studio")):
            os.environ[var] = str(root / sub)
        os.environ["OMNIVISION_ALLOWED_DIRS"] = tmp
        from omnivision import highlights
        for name, plan, seconds, replays, extra in (
                ("desenvolvimento", DEV, DEV_SECONDS, DEV_REPLAYS, {}),
                ("retida", HELD, HELD_SECONDS, HELD_REPLAYS, {"size": (480, 270), "fps": 24, "tone": 1400.0})):
            video = root / f"{name}.mp4"
            truth = build(video, plan, seconds, replays, **extra)
            result = highlights.find_highlights(str(video), markers=truth["markers"])
            s = score(result, truth, seconds)
            print(json.dumps({"fixture": name, "passed": passed(s), **s, "montage_s": result.get("montage_s"),
                              "seconds_per_media_hour": result["cost"]["seconds_per_media_hour"]}))
        print(json.dumps({"measure": "320x180 curta", **_measure(str(root / "retida.mp4"), [58, 222])}))
        hd = root / "hd.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=60", "-f", "lavfi",
                        "-i", "sine=d=60", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(hd)], check=True)
        print(json.dumps({"measure": "1080p30 60 s", **_measure(str(hd), [])}))
        if args.long:
            long = root / "longa.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-stream_loop", "-1", "-i", str(root / "desenvolvimento.mp4"),
                            "-t", str(args.long * 60), "-c", "copy", str(long)], check=True)
            began = time.monotonic()
            m = _measure(str(long), [])
            print(json.dumps({"measure": f"{args.long} min em repetição (simulado, não é live)",
                              "mb": round(long.stat().st_size / 1e6), "wall_s": round(time.monotonic() - began, 1), **m}))


if __name__ == "__main__":
    main()
