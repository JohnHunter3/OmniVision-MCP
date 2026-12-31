"""Texto que pisca na tela: a leitura extra acha avisos curtos sem inventar texto e sem crescer em cena agitada."""
import cv2
import numpy as np
import pytest

from omnivision import ocr


def _clip(path, frame, seconds=6, fps=20):
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (640, 360))
    for i in range(seconds * fps):
        out.write(frame(i / fps))
    out.release()
    return str(path)


def _say(img, text):
    cv2.putText(img, text, (60, 200), cv2.FONT_HERSHEY_DUPLEX, 2.0, (255, 255, 255), 4, cv2.LINE_AA)
    return img


@pytest.mark.parametrize("length", [0.5, 0.25])
def test_short_text_in_a_still_scene_is_read(tmp_path, isolated, length):
    base = np.full((360, 640, 3), 40, np.uint8)
    video = _clip(tmp_path / "curto.mp4", lambda t: _say(base.copy(), "PROMO 4990") if 3.3 <= t < 3.3 + length else base)
    got = ocr.extract_text_timeline(video)
    assert [x["text"].replace(" ", "") for x in got["texts"]] == ["PROMO4990"]
    assert abs(got["texts"][0]["start"] - 3.3) <= 0.25 and got["extra_reads"] >= 1


def test_busy_scene_does_not_trigger_extra_reads(tmp_path, isolated):
    rng = np.random.default_rng(3)
    noise = cv2.resize(rng.integers(0, 255, (24, 40, 3), np.uint8), (1280, 720))
    video = _clip(tmp_path / "agitado.mp4", lambda t: noise[:360, int(t * 100):int(t * 100) + 640].copy())
    got = ocr.extract_text_timeline(video)
    assert got["extra_reads"] == 0 and got["frames_read"] <= 9


def test_zero_inside_a_capital_word_is_the_letter():
    from omnivision.ocr import _case
    assert _case("SÓ H0JE 50% OFF") == "SÓ HOJE 50% OFF" and _case("PR0M0ÇÃ0") == "PROMOÇÃ0"
    for same in ("X200", "A0B1", "R$ 100", "SALA 101", "OFF", "2026", "K0"):
        assert _case(same) == same
