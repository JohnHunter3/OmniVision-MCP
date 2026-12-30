"""Associação de track_objects com detecções injetadas (sem modelo)."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "benchmarks"))

from perception_tracking import injected  # noqa: E402

from omnivision import vision  # noqa: E402


def track(frames):
    """Cada quadro é uma lista de x (ou (x, rótulo)) de caixas 0,1 x 0,2."""
    dets = [[{"label": label, "confidence": 0.9, "bbox": [x, 0.3, 0.1, 0.2]}
             for x, label in (d if isinstance(d, tuple) else (d, "pessoa") for d in f)] for f in frames]
    with injected(dets) as vision:
        return [[p[1] for p in t["points"]] for t in vision.track_objects("x")["tracks"]]


@pytest.mark.parametrize("swap", [False, True])
def test_crossing_keeps_direction(swap):
    a, b = [0.20 + 0.04 * k for k in range(9)], [0.55 - 0.04 * k for k in range(9)]
    tracks = track([[y, x] if swap else [x, y] for x, y in zip(a, b, strict=True)])
    assert sorted(tracks) == sorted([a, b])


def test_reverse_keeps_one_track():
    xs = [0.1, 0.15, 0.2, 0.25, 0.2, 0.15]
    assert track([[x] for x in xs]) == [xs]


def test_one_missed_sample_is_bridged_but_two_are_not():
    assert len(track([[0.1], [0.13], [], [0.19]])) == 1
    assert len(track([[0.1], [0.13], [], [], [0.22]])) == 2


def test_labels_never_mix():
    assert len(track([[(0.1, "pessoa")], [(0.1, "cachorro")]])) == 2


def test_exit_and_distant_entry_get_new_id():
    assert len(track([[0.8], [0.85], [0.05], [0.09]])) == 2


@pytest.mark.parametrize("max_frames,truncated", [(4, True), (60, False)])
def test_says_when_it_did_not_reach_the_end(isolated, tmp_path, monkeypatch, max_frames, truncated):
    path = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=160x90:r=10:d=10", str(path)], check=True)
    monkeypatch.setattr(vision, "detect_in_image", lambda _: [])
    result = vision.track_objects(str(path), max_frames=max_frames)
    assert ("analyzed_until_s" in result) is truncated
