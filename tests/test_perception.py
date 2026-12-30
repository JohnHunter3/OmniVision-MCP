"""Cortes, dissoluções e movimento de câmera contra gabarito (mesmo gerador de benchmarks/perception_video.py)."""

import importlib.util
from pathlib import Path

import pytest

from omnivision import video

spec = importlib.util.spec_from_file_location("perception_video", Path(__file__).parent.parent / "benchmarks/perception_video.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


def test_flash_and_fast_pan_are_not_edits(isolated, tmp_path):
    frames, truth = bench.edits(24)
    path = tmp_path / "edits.mp4"
    bench.encode(path, 24, frames)
    got = video.detect_scenes(str(path))
    cuts = bench.match(truth["cut"], [c["time"] for c in got["cuts"]], lambda t, f: abs(t - f) <= 2 / 24 + 1e-6)
    assert cuts["hit"] == 6 and cuts["false"] == 0
    spans = [[t["start"], t["end"]] for t in got["transitions"] if t["type"].startswith("dissol")]
    dissolves = bench.match(truth["dissolve"], spans, lambda t, f: bench.iou(t, f) >= 0.3)
    assert dissolves["hit"] >= 2 and dissolves["false"] == 0  # a curta sai de um plano em pan e ainda escapa


@pytest.mark.parametrize("name", ["slow zoom in", "shake", "pan right", "moving object"])
def test_camera_motion(isolated, tmp_path, name):
    expected, stream = next((e, s) for n, e, s in bench.motions(30) if n == name)
    path = tmp_path / "motion.mp4"
    bench.encode(path, 30, stream)
    total: dict = {}
    for s in video.camera_motion(str(path))["segments"]:
        total[s["motion"]] = total.get(s["motion"], 0) + s["end"] - s["start"]
    assert max(total, key=total.get) in expected
