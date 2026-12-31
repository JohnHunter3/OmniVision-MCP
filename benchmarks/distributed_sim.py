"""Render simples x coordenador + workers no MESMO computador: tempo com cópia, memória, bytes, emendas e retomada.

Uso: PYTHONPATH=src python benchmarks/distributed_sim.py [--reps 3]
Cada medida roda num processo novo, com cache frio em pasta temporária; só mídia sintética, sem GPU e sem rede.
Dois processos na mesma CPU não dizem nada sobre o ganho de dois computadores.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

MODES = ("simples", "1-worker", "2-workers", "retomada")
LEASE_S = 10.0


def tree_mb() -> float:
    """PSS deste processo e de todos os descendentes."""
    children: dict[int, list[int]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            children.setdefault(int(stat.read_text(encoding="utf-8").rsplit(")", 1)[1].split()[1]), []).append(int(stat.parent.name))
        except (OSError, ValueError):
            pass
    pids, total = [os.getpid()], 0
    while pids:
        pid = pids.pop()
        pids += children.get(pid, [])
        try:
            for line in Path(f"/proc/{pid}/smaps_rollup").read_text(encoding="utf-8").splitlines():
                if line.startswith("Pss:"):
                    total += int(line.split()[1])
        except OSError:
            pass
    return total / 1024


def measure(mode: str, folder: Path) -> dict:
    from omnivision import distributed as dist
    from omnivision import render
    from omnivision.core import OmniError, config

    media = sorted((folder.parent / "media").glob("*.mp4"))
    tl = {"fps": 30, "width": 1280, "height": 720,
          "video": [{"src": str(m), "out": 6.0,
                     **({"transition": {"type": "dissolve", "duration": 0.5}} if i else {})}
                    for i, m in enumerate(media)]}
    out = config().studio_dir / "out.mp4"
    peak, stop = [0.0], threading.Event()

    def sample() -> None:
        while not stop.wait(0.05):
            peak[0] = max(peak[0], tree_mb())

    threading.Thread(target=sample, daemon=True).start()
    extra: dict = {}
    start = time.monotonic()
    if mode == "simples":
        result = render.render(tl, out)
    else:
        if mode == "retomada":  # coordenador cai após 2 aceites; outro retoma
            try:
                dist.render_distributed(tl, out, folder / "coord", lease_s=LEASE_S, stop_after=2)
            except OmniError:
                extra["ate_a_queda_s"] = round(time.monotonic() - start, 2)
        result = dist.render_distributed(tl, out, folder / "coord", workers=1 if mode == "1-worker" else 2,
                                         lease_s=LEASE_S)
        extra |= result["distributed"]
    seconds = time.monotonic() - start
    stop.set()
    shutil.copyfile(out, folder.parent / f"{mode}.mp4")
    return {"seconds": round(seconds, 2), "peak_mb": round(peak[0]), "frames": result["frames"],
            "output_bytes": out.stat().st_size, **extra}


def child(mode: str, folder: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("OMNIVISION_")}
    env |= {f"XDG_{k}_HOME": str(folder / k.lower()) for k in ("CACHE", "DATA", "CONFIG")}
    env |= {"OMNIVISION_STUDIO_DIR": str(folder / "studio"), "OMNIVISION_ALLOWED_DIRS": str(folder.parent),
            "OMNIVISION_USE_GPU": "never", "OMNIVISION_NO_WORKER": "1"}
    folder.mkdir()
    r = subprocess.run([sys.executable, __file__, "--child", mode, str(folder)], env=env, check=True,
                       stdout=subprocess.PIPE)
    return json.loads(r.stdout.splitlines()[-1])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--child", nargs=2)
    args = ap.parse_args()
    if args.child:
        print(json.dumps(measure(args.child[0], Path(args.child[1]))))
        return
    from omnivision import distributed as dist
    from omnivision.core import run, tool

    with tempfile.TemporaryDirectory(prefix="omni-dist-") as tmp:
        root = Path(tmp)
        (root / "media").mkdir()
        for i, pattern in enumerate(("testsrc2", "smptehdbars", "rgbtestsrc", "testsrc")):
            run([tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", f"{pattern}=s=1280x720:r=30:d=7", "-f",
                 "lavfi", "-i", f"sine=f={220 * (i + 1)}:d=7", "-shortest", "-c:v", "libx264", "-preset", "veryfast",
                 "-pix_fmt", "yuv420p", "-c:a", "aac", str(root / "media" / f"{i}.mp4")])
        runs: dict[str, list[dict]] = {m: [] for m in MODES}
        for rep in range(args.reps):
            for mode in MODES:
                runs[mode].append(child(mode, root / f"{mode}-{rep}"))
                shutil.rmtree(root / f"{mode}-{rep}")
        report = {"source_bytes": sum(f.stat().st_size for f in (root / "media").iterdir()), "lease_s": LEASE_S,
                  "reps": args.reps}
        for mode, rows in runs.items():
            report[mode] = rows[-1] | {k: statistics.median(r[k] for r in rows) for k in ("seconds", "peak_mb")}
            report[mode]["check"] = dist.check_delivery(root / f"{mode}.mp4", rows[-1]["frames"], 30,
                                                        root / "simples.mp4")
        print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
