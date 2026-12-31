#!/usr/bin/env python3
"""Cuts, dissolves, fades and camera motion against known answers, on synthetic video at 24, 30 and 60 fps.

    python benchmarks/perception_video.py [--out results.json]

Tolerances were fixed before the first run: a cut counts within 2 frames; a dissolve or fade counts when the detected
interval overlaps the true one by at least 0.3 (intersection over union); one detection never counts twice. Camera motion
counts when the label that covers most of the clip is the expected one.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

W, H = 480, 270


def canvas(seed: int, size: tuple[int, int] = (H * 2, W * 2)) -> np.ndarray:
    """A textured picture with its own palette, so different seeds are different shots."""
    rng = np.random.default_rng(seed)
    base = rng.integers(40, 200, 3)
    img = np.full((*size, 3), base, np.uint8)
    for _ in range(260):
        color = tuple(int(c) for c in np.clip(base + rng.integers(-110, 110, 3), 0, 255))
        x, y = int(rng.integers(0, size[1])), int(rng.integers(0, size[0]))
        if rng.random() < 0.5:
            cv2.circle(img, (x, y), int(rng.integers(6, 46)), color, -1)
        else:
            cv2.rectangle(img, (x, y), (x + int(rng.integers(8, 90)), y + int(rng.integers(8, 70))), color, -1)
    return img


def view(img: np.ndarray, x: float = 0.0, y: float = 0.0, zoom: float = 1.0) -> np.ndarray:
    """What a camera sees: the centre of the picture shifted by (x, y) and magnified."""
    cx, cy = img.shape[1] / 2 + x, img.shape[0] / 2 + y
    m = np.array([[zoom, 0, W / 2 - zoom * cx], [0, zoom, H / 2 - zoom * cy]], dtype=np.float32)
    return cv2.warpAffine(img, m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


def encode(path: Path, fps: int, frames) -> None:
    proc = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
                             "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                             "-pix_fmt", "yuv420p", str(path)], stdin=subprocess.PIPE)
    assert proc.stdin
    for frame in frames:
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    if proc.wait():
        raise RuntimeError(f"ffmpeg failed for {path.name}")


def edits(fps: int, holdout: bool = False) -> tuple[list[np.ndarray], dict]:
    """Shots joined by cuts, 3 dissolves (0.5, 1 and 2 s) and 1 fade through black; a flash and a fast pan are traps."""
    truth: dict = {"cut": [], "dissolve": [], "fade": []}
    frames: list[np.ndarray] = []

    def shot(seed: int, seconds: float, pan: float = 0.0, flash_at: float | None = None) -> list[np.ndarray]:
        img, out = canvas(seed + (100 if holdout else 0)), []
        for i in range(int(seconds * fps)):
            frame = view(img, x=pan * i / fps)
            if flash_at is not None and int(flash_at * fps) <= i < int(flash_at * fps) + 2:
                frame = np.clip(frame.astype(np.int16) + 120, 0, 255).astype(np.uint8)
            out.append(frame)
        return out

    def cut(seed: int, seconds: float, **kw) -> None:
        if frames:
            truth["cut"].append(len(frames) / fps)
        frames.extend(shot(seed, seconds, **kw))

    def dissolve(seed: int, seconds: float, length: float) -> None:
        nxt, n = shot(seed, seconds), int(length * fps)
        start = len(frames) - n
        for i in range(n):
            a = (i + 1) / (n + 1)
            frames[start + i] = cv2.addWeighted(frames[start + i], 1 - a, nxt[i], a, 0)
        truth["dissolve"].append([start / fps, len(frames) / fps])
        frames.extend(nxt[n:])

    cut(1, 3)
    cut(2, 3)
    cut(3, 3, flash_at=1.5)        # a flash is not a cut
    lengths = (0.7, 1.5, 3.0) if holdout else (0.5, 1.0, 2.0)
    cut(4, 3, pan=-90 if holdout else 150)  # neither is a fast pan
    dissolve(5, 4, lengths[0])
    cut(6, 3)
    dissolve(7, 4, lengths[1])
    cut(8, 3)
    dissolve(9, 6, lengths[2])
    n = int(fps * 0.8)             # fade to black and back
    start = len(frames) - n
    for i in range(n):
        frames[start + i] = (frames[start + i] * (1 - (i + 1) / n)).astype(np.uint8)
    nxt = shot(10, 3)
    frames.extend((nxt[i] * min(1.0, i / n)).astype(np.uint8) for i in range(len(nxt)))
    truth["fade"] = [[start / fps, (start + n) / fps], [(start + n) / fps, (start + 2 * n) / fps]]
    cut(11, 3)
    return frames, truth


def motions(fps: int):
    """Name, accepted labels, frames. 4 s each."""
    img, other = canvas(21), canvas(22, (90, 90))
    n = 4 * fps

    def moving_object():
        for i in range(n):
            frame = view(img).copy()
            x = int((W - 90) * i / n)
            frame[90:180, x:x + 90] = other
            yield frame

    rng = np.random.default_rng(3)
    yield "still", {"estática"}, (view(img) for _ in range(n))
    yield "pan right", {"pan_direita"}, (view(img, x=60 * i / fps) for i in range(n))
    yield "pan left", {"pan_esquerda"}, (view(img, x=-60 * i / fps) for i in range(n))
    yield "slow pan right", {"pan_direita"}, (view(img, x=12 * i / fps) for i in range(n))
    yield "tilt down", {"tilt_baixo"}, (view(img, y=60 * i / fps) for i in range(n))
    yield "tilt up", {"tilt_cima"}, (view(img, y=-60 * i / fps) for i in range(n))
    yield "zoom in", {"zoom_in"}, (view(img, zoom=1 + 0.12 * i / fps) for i in range(n))
    yield "slow zoom in", {"zoom_in"}, (view(img, zoom=1 + 0.03 * i / fps) for i in range(n))
    yield "zoom out", {"zoom_out"}, (view(img, zoom=1.6 - 0.12 * i / fps) for i in range(n))
    yield "moving object", {"estática", "movimento_de_objetos_ou_tremor"}, moving_object()
    yield "shake", {"movimento_de_objetos_ou_tremor"}, (view(img, *rng.uniform(-7, 7, 2)) for _ in range(n))


def iou(a: list[float], b: list[float]) -> float:
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    union = max(a[1], b[1]) - min(a[0], b[0])
    return inter / union if union > 0 else 0.0


def match(truth: list, found: list, ok) -> dict:
    used: set[int] = set()
    errors = []
    for t in truth:
        candidates = [i for i in range(len(found)) if i not in used and ok(t, found[i])]
        if candidates:
            best = min(candidates, key=lambda i: abs(np.mean(found[i]) - np.mean(t)))
            used.add(best)
            errors.append(abs(float(np.mean(found[best]) - np.mean(t))))
    hit = len(used)
    return {"true": len(truth), "found": len(found), "hit": hit, "false": len(found) - hit,
            "mean_error_s": round(float(np.mean(errors)), 3) if errors else None}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--holdout", action="store_true", help="other pictures, dissolve lengths and pan: not used to tune")
    args = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="omnivision-perception-"))
    os.environ["XDG_CACHE_HOME"] = str(work / "cache")
    os.environ.setdefault("OMNIVISION_STUDIO_DIR", str(work / "studio"))
    from omnivision import video

    report: dict = {"edits": {}, "camera": {}}
    for fps in (24, 30, 60):
        frames, truth = edits(fps, args.holdout)
        path = work / f"edits{fps}.mp4"
        encode(path, fps, frames)
        got = video.detect_scenes(str(path))
        found = {"cut": [c["time"] for c in got["cuts"]],
                 "dissolve": [[t["start"], t["end"]] for t in got["transitions"] if t["type"].startswith("dissol")],
                 "fade": [[t["start"], t["end"]] for t in got["transitions"] if t["type"].startswith("fade")]}
        report["edits"][fps] = {"cut": match(truth["cut"], found["cut"], lambda t, f, fps=fps: abs(t - f) <= 2 / fps + 1e-6),
                                "dissolve": match(truth["dissolve"], found["dissolve"], lambda t, f: iou(t, f) >= 0.3),
                                "fade": match(truth["fade"], found["fade"], lambda t, f: iou(t, f) >= 0.3),
                                "sampled_fps": got["sampled_fps"], "truth": truth, "detected": found}
    for name, expected, stream in motions(30):
        clip = work / f"motion_{name.replace(' ', '_')}.mp4"
        encode(clip, 30, stream)
        result = video.camera_motion(str(clip))
        total: dict[str, float] = {}
        for s in result["segments"]:
            total[s["motion"]] = total.get(s["motion"], 0.0) + s["end"] - s["start"]
        label = max(total, key=lambda k: total[k]) if total else "nenhum"
        report["camera"][name] = {"expected": sorted(expected), "got": label, "ok": label in expected,
                                  "share": round(total.get(label, 0.0) / 4.0, 2), "stability": result["stability"],
                                  "shake_index": result["shake_index"]}
    for fps, r in report["edits"].items():
        print(fps, "fps", {k: f"{r[k]['hit']}/{r[k]['true']} (+{r[k]['false']} false)" for k in ("cut", "dissolve", "fade")})
    for name, r in report["camera"].items():
        print(f"{name:16} expected {'/'.join(r['expected'])}  got {r['got']} ({r['share']:.0%}, {r['stability']})  "
              f"{'ok' if r['ok'] else 'MISS'}")
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
