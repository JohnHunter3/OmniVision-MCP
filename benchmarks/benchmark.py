#!/usr/bin/env python3
"""Benchmark reproduzível com mídia sintética (60 s, 1080x1920, fala + cortes). Cache isolado."""

from __future__ import annotations

import json
import os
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


def make_media(d: Path) -> Path:
    parts = []
    colors = ["0x204080", "0x803020", "0x206030", "0x505050"]
    for i in range(12):
        parts.append(d / f"p{i}.mp4")
        synth.scene(parts[-1], colors[i % 4], f"OFERTA {i + 1}: R$ {100 + i},90", "1080x1920", 5.0,
                    f"drawbox=x=100+{i % 4}*180:y=300+{i % 5}*220:w=360:h=360:color=white@0.5:t=fill")
    voice, padded = d / "v.wav", d / "v60.wav"
    synth.speech(voice, " ".join([synth.SPEECH] * 10))
    synth.ff("-i", voice, "-af", "apad", "-t", "60", padded)
    out = d / "bench60.mp4"
    synth.concat(parts, out, padded)
    return out


def vram_used() -> int:
    r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                       capture_output=True, text=True)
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
    with tempfile.TemporaryDirectory(prefix="omnibench-") as tmp:
        d = Path(tmp)
        media = make_media(d)
        real_models = Path.home() / ".local/share/omnivision/models"
        results: dict = {"media": {"duration_s": 60, "resolution": "1080x1920",
                                   "size_mb": round(media.stat().st_size / 1e6, 2)}, "runs": {}}
        for mode in ("quick", "standard", "deep"):
            env = dict(os.environ, XDG_CACHE_HOME=str(d / f"cache-{mode}"), XDG_DATA_HOME=str(d / "data"),
                       OMNIVISION_ALLOWED_DIRS=tmp)
            (d / "data/omnivision").mkdir(parents=True, exist_ok=True)
            link = d / "data/omnivision/models"
            if not link.exists():
                link.symlink_to(real_models)
            cmd = [sys.executable, "-m", "omnivision.cli", "analyze", str(media), "--mode", mode]
            cold = measure(cmd, env)
            warm = measure(cmd, env)
            summary = json.loads(cold.pop("stdout"))
            warm.pop("stdout")
            full = measure([*cmd, "--full"], env).pop("stdout")
            cache = sum(f.stat().st_size for f in (d / f"cache-{mode}").rglob("*") if f.is_file())
            compact = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
            results["runs"][mode] = {
                "cold": cold, "cached": warm, "cache_mb": round(cache / 1e6, 2),
                "summary_chars": len(compact), "full_json_chars": len(full),
                "warnings": summary.get("warnings", [])}
            print(mode, json.dumps(results["runs"][mode]), flush=True)
    # tokens aproximados: texto = chars/4; imagem = largura*altura/750
    standard = results["runs"]["standard"]
    results["context_estimate"] = {
        "summary_tokens": standard["summary_chars"] // 4, "full_json_tokens": standard["full_json_chars"] // 4,
        "one_frame_per_second_768x1365_tokens": 60 * (768 * 1365 // 750), "note": "estimativas"}
    out = ROOT / "benchmarks/results.json"
    out.write_text(json.dumps(results, indent=1) + "\n")
    print(json.dumps(results["context_estimate"]))


if __name__ == "__main__":
    main()
