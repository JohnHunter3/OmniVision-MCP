"""Sincronia áudio/vídeo contra atraso e deriva conhecidos: um clarão e um bipe a cada evento."""

import subprocess

import pytest

from omnivision import audio
from omnivision.core import OmniError

EVENTS = [1.0, 3.0, 5.0, 7.0, 9.0]


def clip(path, offset=0.0, drift=0.0, flashes=True):
    """Bipe em cada evento + offset + drift*t; clarão de um décimo de segundo no evento."""
    flash = "+".join(f"between(t,{t},{t + 0.1})" for t in EVENTS) if flashes else "0"
    beeps = "+".join(f"between(t,{t + offset + drift * t:.4f},{t + offset + drift * t + 0.08:.4f})" for t in EVENTS)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=160x90:r=30:d=11",
                    "-f", "lavfi", "-i", f"aevalsrc='0.5*sin(2*PI*1000*t)*({beeps})':s=48000:d=11",
                    "-vf", f"drawbox=c=white:t=fill:enable='{flash}'", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-shortest", str(path)], check=True)
    return str(path)


@pytest.mark.parametrize("offset", [0.0, 0.12, -0.08])
def test_constant_offset(isolated, tmp_path, offset):
    r = audio.measure_av_sync(clip(tmp_path / "a.mp4", offset))
    assert r["pairs"] == 5 and r["offset_s"] == pytest.approx(offset, abs=0.04)
    assert r["correction_s"] == pytest.approx(-offset, abs=0.04) and abs(r["drift_ms_per_min"]) < 200
    assert r["audio"] == ("no tempo" if not offset else "atrasado" if offset > 0 else "adiantado")


def test_progressive_drift(isolated, tmp_path):
    r = audio.measure_av_sync(clip(tmp_path / "d.mp4", drift=0.02))  # 1200 ms por minuto
    assert r["drift_ms_per_min"] == pytest.approx(1200, abs=250)
    assert r["end_s"] - r["start_s"] == pytest.approx(0.16, abs=0.05) and "deriva" in r["note"]


def test_without_markers_it_says_so(isolated, tmp_path):
    with pytest.raises(OmniError, match="clarão"):
        audio.measure_av_sync(clip(tmp_path / "n.mp4", flashes=False))
