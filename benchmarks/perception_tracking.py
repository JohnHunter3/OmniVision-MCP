"""Mede track_objects contra gabarito sintético.

Parte A (associação): detecções injetadas, sem modelo, determinística.
Parte B (--real): placas de PARE desenhadas e o YOLOX local; não mede pessoas nem cenas reais.

Uso: python benchmarks/perception_tracking.py [--set dev|holdout] [--real]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import resource
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

INTERVAL = 0.5
FRAMES = 16
SETS = {"dev": range(0, 200), "holdout": range(5000, 5200)}
# Fixadas antes da primeira medição: fração máxima de cenários com IDs misturados (mix) ou
# com um sujeito partido em vários IDs (frag). None = fragmentar é o comportamento esperado.
TOLERANCE = {
    "parallel": (0.0, 0.0),
    "crossing": (0.05, 0.05),
    "crossing_hidden": (0.20, None),
    "short_gap": (0.0, 0.05),
    "long_gap": (0.0, None),
    "exit_enter": (0.0, None),
    "fast": (0.0, 0.10),
    "stop_reverse": (0.0, 0.10),
    "two_labels": (0.0, 0.05),
}


def scenario(kind: str, seed: int) -> list[list[tuple[str, str, list[float]]]]:
    """Quadros com (identidade verdadeira, rótulo, bbox normalizada)."""
    rng = random.Random(f"{kind}-{seed}")
    w, h = rng.uniform(0.07, 0.13), rng.uniform(0.2, 0.32)
    y = rng.uniform(0.2, 0.4)
    mid = FRAMES // 2 + rng.uniform(-1, 1)

    def box(x: float, top: float) -> list[float]:
        def jitter(size: float) -> float:
            return rng.uniform(-0.03, 0.03) * size
        return [round(x + jitter(w), 4), round(top + jitter(h), 4),
                round(w + jitter(w), 4), round(h + jitter(h), 4)]

    va, vb = rng.uniform(0.1, 0.4) * w, rng.uniform(0.1, 0.4) * w
    frames: list[list[tuple[str, str, list[float]]]] = [[] for _ in range(FRAMES)]
    if kind in ("crossing", "crossing_hidden", "two_labels"):
        dy = rng.uniform(0.02, 0.15) * h
        other = "cachorro" if kind == "two_labels" else "pessoa"
        for k in range(FRAMES):
            xa, xb = 0.45 + va * (k - mid), 0.45 - vb * (k - mid)
            hidden = kind == "crossing_hidden" and abs(xa - xb) < 0.35 * w
            frames[k].append(("a", "pessoa", box(xa, y)))
            if not hidden:
                frames[k].append(("b", other, box(xb, y + dy)))
    elif kind == "parallel":
        for k in range(FRAMES):
            frames[k] += [("a", "pessoa", box(0.1 + va * k, 0.05)), ("b", "pessoa", box(0.8 - vb * k, 0.6))]
    elif kind in ("short_gap", "long_gap"):
        first = rng.randint(4, 8)
        missing = range(first, first + (1 if kind == "short_gap" else rng.randint(3, 5)))
        for k in range(FRAMES):
            frames[k].append(("s", "pessoa", box(0.85, 0.65)))
            if k not in missing:
                frames[k].append(("a", "pessoa", box(0.1 + va * 0.75 * k, 0.1)))
    elif kind == "exit_enter":  # A sai pela direita, B entra pela esquerda, A volta depois
        for k in range(FRAMES):
            if k < 5:
                frames[k].append(("a", "pessoa", box(0.7 + va * k, y)))
            if 5 <= k:
                frames[k].append(("b", "pessoa", box(0.02 + vb * (k - 5), y)))
            if k >= 11:
                frames[k].append(("a", "pessoa", box(0.95 - va * (k - 11), y)))
    elif kind == "fast":
        step = rng.uniform(0.45, 0.8) * w
        for k in range(FRAMES):
            frames[k].append(("a", "pessoa", box(0.02 + step * k * 0.9, y)))
    elif kind == "stop_reverse":
        turn = rng.randint(5, 9)
        after = rng.choice((0.0, -1.0))
        step = rng.uniform(0.2, 0.5) * w
        for k in range(FRAMES):
            x = 0.1 + step * (min(k, turn) + after * max(0, k - turn))
            frames[k].append(("a", "pessoa", box(x, y)))
    for f in frames:
        rng.shuffle(f)  # ordem de confiança do detector é arbitrária
    return frames


@contextmanager
def injected(frames: list[list[dict]]):
    """Roda track_objects de verdade, trocando só o arquivo e o detector."""
    from omnivision import vision
    names = ("safe_path", "cached", "_times", "load_frame", "detect_in_image")
    saved = {n: getattr(vision, n) for n in names}
    vision.safe_path = lambda p: p
    vision.cached = lambda p, op, params, compute: (compute(None), False)
    vision._times = lambda *a: [k * INTERVAL for k in range(len(frames))]
    vision.load_frame = lambda path, t, width: (round(t / INTERVAL), t)
    vision.detect_in_image = lambda k: frames[k]
    try:
        yield vision
    finally:
        for n, f in saved.items():
            setattr(vision, n, f)


def run_scenario(kind: str, seed: int) -> dict:
    truth = scenario(kind, seed)
    frames = [[{"label": label, "confidence": 0.9, "bbox": b} for _, label, b in f] for f in truth]
    owner = {(k * INTERVAL, *b): gt for k, f in enumerate(truth) for gt, _, b in f}
    with injected(frames) as vision:
        tracks = vision.track_objects("sintetico")["tracks"]
    ids = [[owner[tuple(p)] for p in t["points"]] for t in tracks]
    switches = sum(a != b for t in ids for a, b in zip(t, t[1:], strict=False))
    per_gt = {gt: sum(gt in t for t in ids) for gt in set(owner.values())}
    return {"mix": switches > 0, "frag": any(n > 1 for n in per_gt.values())}


def association(name: str) -> dict:
    out = {}
    for kind, (max_mix, max_frag) in TOLERANCE.items():
        runs = [run_scenario(kind, s) for s in SETS[name]]
        mix, frag = (round(sum(r[k] for r in runs) / len(runs), 3) for k in ("mix", "frag"))
        out[kind] = {"mix": mix, "frag": frag,
                     "ok": mix <= max_mix and (max_frag is None or frag <= max_frag)}
    return out


def stop_sign(img, cx: int, cy: int, r: int) -> None:
    import cv2
    import numpy as np
    angles = np.pi / 8 + np.arange(8) * np.pi / 4
    pts = np.stack((cx + r * np.cos(angles), cy + r * np.sin(angles)), 1).astype(np.int32)
    cv2.fillPoly(img, [pts], (30, 30, 200))
    cv2.polylines(img, [pts], True, (255, 255, 255), max(2, r // 14), cv2.LINE_AA)
    scale = r / 45
    (tw, th), _ = cv2.getTextSize("STOP", cv2.FONT_HERSHEY_DUPLEX, scale, max(2, r // 14))
    cv2.putText(img, "STOP", (cx - tw // 2, cy + th // 2), cv2.FONT_HERSHEY_DUPLEX, scale,
                (255, 255, 255), max(2, r // 14), cv2.LINE_AA)


def real_detector() -> dict:
    """Detector e rastreador reais sobre quadros desenhados (dois cenários, 16 amostras cada)."""
    import numpy as np

    from omnivision import vision

    def render(kind: str) -> list:
        frames, centers = [], []
        for k in range(FRAMES):
            img = np.full((540, 960, 3), (150, 130, 110), np.uint8)
            here = {"a": (120 + 45 * k, 160)}
            if kind == "gap_and_static":
                here = {"a": (120 + 30 * k, 160), "b": (760, 400)}
                if k == 7:
                    del here["a"]
            else:
                here["b"] = (840 - 45 * k, 380)
            for cx, cy in here.values():
                stop_sign(img, cx, cy, 75)
            frames.append(img)
            centers.append(here)
        return [frames, centers]

    out = {}
    for kind in ("parallel_opposite", "gap_and_static"):
        frames, centers = render(kind)
        seen: list[list[dict]] = []
        detector = vision.detect_in_image
        with injected(frames) as v:
            def detect(k, frames=frames, seen=seen, detector=detector):
                seen.append(detector(frames[k]))
                return seen[-1]
            v.detect_in_image = detect
            started = time.perf_counter()
            tracks = v.track_objects("sintetico")["tracks"]
            elapsed = time.perf_counter() - started

        def owner(point, centers=centers):
            t, x, y, w, h = point
            here = centers[round(t / INTERVAL)]
            px, py = (x + w / 2) * 960, (y + h / 2) * 540
            gt, (cx, cy) = min(here.items(), key=lambda i: abs(i[1][0] - px) + abs(i[1][1] - py))
            return gt if abs(cx - px) + abs(cy - py) < 40 else "falso"

        ids = [[owner(p) for p in t["points"]] for t in tracks]
        total = sum(len(c) for c in centers)
        out[kind] = {"recall": round(sum(i != "falso" for t in ids for i in t) / total, 3),
                     "labels": sorted({d["label"] for f in seen for d in f}), "tracks": len(tracks),
                     "switches": sum(a != b for t in ids for a, b in zip(t, t[1:], strict=False)),
                     "seconds": round(elapsed, 2)}
    out["peak_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", choices=SETS, default="dev")
    parser.add_argument("--real", action="store_true")
    args = parser.parse_args()
    data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "omnivision/models"
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("CACHE", "DATA", "CONFIG"):
            os.environ[f"XDG_{name}_HOME"] = f"{tmp}/{name.lower()}"
        (Path(tmp) / "data/omnivision").mkdir(parents=True)
        if data.is_dir():
            (Path(tmp) / "data/omnivision/models").symlink_to(data)
        if args.real:
            print(json.dumps(real_detector(), indent=1, ensure_ascii=False))
        else:
            print(json.dumps({"set": args.set, **association(args.set)}, indent=1))


if __name__ == "__main__":
    main()
