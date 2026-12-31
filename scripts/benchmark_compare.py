#!/usr/bin/env python3
"""Compara duas versões do código no mesmo ambiente: tempo, CPU, RAM, VRAM, cache e tamanho do resultado.

Uso: .venv/bin/python scripts/benchmark_compare.py --old /pasta/da/versao/antiga --out rel.json video.mp4 [...]
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
CODE = ("import json,sys,time; from omnivision import analyze as a; t=time.monotonic(); d=a.analyze(sys.argv[1], sys.argv[2], 'analise tudo');"
        "s=json.dumps(a.summarize(d), ensure_ascii=False); print(json.dumps({'s': round(time.monotonic()-t,2), 'chars': len(s), 'errors': d.get('errors') or d.get('warnings') or []}))")


def vram() -> int:
    r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], capture_output=True, text=True, encoding="utf-8")
    return int(r.stdout.split()[0]) if r.returncode == 0 and r.stdout.strip() else 0


def measure(src: Path, video: str, mode: str, cache: Path, models: Path) -> dict:
    data = cache / "data"
    (data / "omnivision").mkdir(parents=True, exist_ok=True)
    if not (data / "omnivision/models").exists():
        (data / "omnivision/models").symlink_to(models)
    env = os.environ | {"PYTHONPATH": str(src / "src"), "XDG_CACHE_HOME": str(cache), "XDG_DATA_HOME": str(data), "XDG_CONFIG_HOME": str(cache / "cfg"),
                        "OMNIVISION_STUDIO_DIR": str(cache / "studio"), "OMNIVISION_ALLOWED_DIRS": str(Path(video).parent)}
    base, t0 = vram(), time.monotonic()
    p = subprocess.Popen([sys.executable, "-c", CODE, video, mode], env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    me, ram, gpu, cpu, n = psutil.Process(p.pid), 0, 0, {}, 0
    while p.poll() is None:
        try:
            tree = [me, *me.children(recursive=True)]
        except psutil.Error:
            break
        total = 0
        for q in tree:
            try:
                total += q.memory_info().rss
                t = q.cpu_times()
                cpu[q.pid] = t.user + t.system
            except psutil.Error:
                pass
        ram, n = max(ram, total), n + 1
        if n % 5 == 0:
            gpu = max(gpu, vram() - base)
        time.sleep(0.1)
    out = p.communicate()[0].strip().splitlines()
    r = json.loads(out[-1]) if p.returncode == 0 and out else {"failed": p.returncode}
    return r | {"wall_s": round(time.monotonic() - t0, 1), "cpu_s": round(sum(cpu.values()), 1), "ram_mb": round(ram / 1e6), "vram_mb": max(0, gpu)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("videos", nargs="+")
    ap.add_argument("--old", required=True)
    ap.add_argument("--mode", default="standard")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    models = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "omnivision/models"
    work, rows = Path(tempfile.mkdtemp(prefix="omnivision-bench-")), []
    try:
        for v in map(lambda x: str(Path(x).resolve()), a.videos):
            for name, src in (("antiga", Path(a.old).resolve()), ("atual", ROOT)):
                cache = work / name
                cold = measure(src, v, a.mode, cache, models)
                size = sum(f.stat().st_size for f in cache.rglob("*") if f.is_file() and not f.is_symlink())
                hot = measure(src, v, a.mode, cache, models)
                rows.append({"video": Path(v).name, "version": name, "load": round(os.getloadavg()[0], 1), "cold": cold, "cached": hot, "cache_mb": round(size / 1e6, 1)})
                print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if a.out:
        Path(a.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
