#!/usr/bin/env python3
"""Reproducible benchmark on synthetic media (1080x1920, speech and cuts), with an isolated cache.

    python benchmarks/benchmark.py                                  # 60 s, quick/standard/deep
    python benchmarks/benchmark.py --seconds 15 60 300 --modes quick standard --out /tmp/r.json
    PYTHONPATH=/other/checkout/src python benchmarks/benchmark.py   # measure another version
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import synth  # noqa: E402


def make_media(d: Path, seconds: int) -> Path:
    colors = ["0x204080", "0x803020", "0x206030", "0x505050"]
    base = []
    for i in range(12):
        base.append(d / f"p{i}.mp4")
        if not base[-1].exists():
            synth.scene(base[-1], colors[i % 4], f"OFERTA {i + 1}: R$ {100 + i},90", "1080x1920", 5.0,
                        f"drawbox=x=100+{i % 4}*180:y=300+{i % 5}*220:w=360:h=360:color=white@0.5:t=fill")
    voice, padded = d / f"v{seconds}.wav", d / f"a{seconds}.wav"
    synth.speech(voice, " ".join([synth.SPEECH] * max(1, seconds // 6)))
    synth.ff("-i", voice, "-af", "apad", "-t", str(seconds), padded)
    out = d / f"bench{seconds}.mp4"
    synth.concat([base[i % 12] for i in range(max(1, seconds // 5))], out, padded)
    return out


def versions() -> dict:
    from importlib.metadata import version

    import omnivision
    ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, encoding="utf-8").stdout.split()[2]
    return {"omnivision": omnivision.__version__, "source": str(Path(omnivision.__file__).parent),
            "python": platform.python_version(), "ffmpeg": ffmpeg, "kernel": platform.release(),
            **{p: version(p) for p in ("mcp", "numpy", "opencv-python-headless", "onnxruntime", "rapidocr", "librosa", "sherpa-onnx")}}


def vram_used() -> int:
    r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                       capture_output=True, text=True, encoding="utf-8")
    return int(r.stdout.split()[0]) if r.returncode == 0 and r.stdout else 0


def measure(cmd: list[str], env: dict) -> dict:
    base = vram_used()
    peak_rss, peak_vram, cpu, stop = 0, base, {}, threading.Event()
    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    top = psutil.Process(proc.pid)

    def sample():
        nonlocal peak_rss, peak_vram
        n = 0
        while not stop.is_set():
            rss = 0
            try:
                for p in [top, *top.children(recursive=True)]:
                    try:
                        rss += p.memory_info().rss
                        t = p.cpu_times()
                        cpu[p.pid] = t.user + t.system
                    except psutil.Error:
                        pass
            except psutil.Error:
                pass
            peak_rss = max(peak_rss, rss)
            if n % 5 == 0:
                peak_vram = max(peak_vram, vram_used())
            n += 1
            time.sleep(0.1)

    th = threading.Thread(target=sample)
    th.start()
    out, err = proc.communicate()
    stop.set()
    th.join()
    wall = time.monotonic() - t0
    if proc.returncode:
        raise SystemExit(err.decode()[-800:])
    return {"seconds": round(wall, 2), "cpu_seconds": round(sum(cpu.values()), 1),
            "peak_ram_mb": round(peak_rss / 1e6), "vram_delta_mb": max(0, peak_vram - base),
            "stdout": out.decode()}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=int, nargs="+", default=[60])
    ap.add_argument("--modes", nargs="+", default=["quick", "standard", "deep"])
    ap.add_argument("--out", type=Path, default=ROOT / "benchmarks/results.json")
    args = ap.parse_args()
    real_models = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "omnivision/models"
    results: dict = {"versions": versions(), "load_average_at_start": os.getloadavg()[0], "videos": {}}
    with tempfile.TemporaryDirectory(prefix="omnibench-") as tmp:
        d = Path(tmp)
        (d / "data/omnivision").mkdir(parents=True)
        (d / "data/omnivision/models").symlink_to(real_models)
        for seconds in args.seconds:
            media = make_media(d, seconds)
            video = results["videos"][f"{seconds}s"] = {"resolution": "1080x1920", "size_mb": round(media.stat().st_size / 1e6, 2), "runs": {}}
            for mode in args.modes:
                cache_dir = d / f"cache-{seconds}-{mode}"
                env = dict(os.environ, XDG_CACHE_HOME=str(cache_dir), XDG_DATA_HOME=str(d / "data"), OMNIVISION_ALLOWED_DIRS=tmp)
                cmd = [sys.executable, "-m", "omnivision.cli", "analyze", str(media), "--mode", mode]
                cold = measure(cmd, env)
                warm = measure(cmd, env)
                summary = json.loads(cold.pop("stdout"))
                warm.pop("stdout")
                full = json.loads(measure([*cmd, "--full"], env).pop("stdout"))["results"]
                cache = sum(f.stat().st_size for f in cache_dir.rglob("*") if f.is_file())
                video["runs"][mode] = {
                    "cold": cold, "cached": warm, "cache_mb": round(cache / 1e6, 2),
                    "summary_chars": len(json.dumps(summary, ensure_ascii=False, separators=(",", ":"))),
                    "quality": {k: len(v) for k, v in full.items() if isinstance(v, (list, dict, str))},
                    "warnings": summary.get("warnings", [])}
                print(seconds, mode, json.dumps(video["runs"][mode]), flush=True)
    args.out.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
