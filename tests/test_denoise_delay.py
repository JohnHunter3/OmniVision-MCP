"""A redução de ruído sem rede neural não desloca o som no tempo."""

import subprocess

import numpy as np
import pytest

from omnivision import voice


@pytest.mark.parametrize("rate", [22050, 48000])
def test_fallback_denoise_keeps_timing_and_length(rate):
    x = np.zeros(rate * 3, np.float32)
    x[rate:rate * 3 // 2] = np.random.default_rng(1).uniform(-0.5, 0.5, rate // 2)
    out = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0", "-af",
                          voice._afftdn("nr=14:nf=-40:tn=1"), "-f", "f32le", "-ar", str(rate), "pipe:1"],
                         input=x.tobytes(), capture_output=True, check=True).stdout
    y = np.frombuffer(out, np.float32)
    n = min(len(x), len(y))
    lag = int(np.argmax(np.fft.irfft(np.fft.rfft(y[:n], 2 * n) * np.conj(np.fft.rfft(x[:n], 2 * n)))[: rate // 10]))
    assert lag <= 2 and abs(len(y) - len(x)) <= 2
