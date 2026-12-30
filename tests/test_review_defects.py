"""Defeitos provocados em renders sintéticos curtos e os controles corretos correspondentes."""

import itertools

import pytest
from synth import FONT, ff

from omnivision import projects, quality

X = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
TEXT = "Oferta especial de verao"


@pytest.fixture(scope="module")
def folder(tmp_path_factory, isolated):
    return tmp_path_factory.mktemp("revisao")


def clip(folder, name, source="color=c=0x305070", vf=None, extra=()):
    ff("-f", "lavfi", "-i", f"{source}{':' if '=' in source else '='}s=640x360:r=25:d=2", *(["-vf", vf] if vf else []), *X, *extra, folder / name)
    return str(folder / name)


def draw(text=TEXT, size=44, color="white", x="(w-tw)/2", y="h*0.45", extra=":borderw=3:bordercolor=black"):
    return f"drawtext=fontfile={FONT}:text='{text}':fontsize={size}:fontcolor={color}:x={x}:y={y}{extra}"


def codes(path, check, group="technical"):
    return {i["code"] for i in quality.review_render(path, checks=[check])[group]}


@pytest.mark.parametrize(("name", "color", "kw"), [
    ("contorno", "0xF2F2F2", {}),
    ("caixa", "0xF2F2F2", {"extra": ":box=1:boxcolor=black@0.8:boxborderw=8"}),
    ("amarelo", "0xF0E040", {"color": "yellow"}),
])
def test_wide_text_inside_frame_is_not_cut(folder, name, color, kw):
    found = codes(clip(folder, f"{name}.mp4", f"color=c={color}", draw(**kw)), "text")
    assert not found & {"text_cut", "low_contrast_text"}


@pytest.mark.parametrize(("name", "kw"), [("direita", {"x": "w-tw*0.6"}), ("esquerda", {"x": "-tw*0.3"}), ("baixo", {"y": "h-th*0.55"})])
def test_text_out_of_frame_is_still_found(folder, name, kw):
    assert "text_cut" in codes(clip(folder, f"{name}.mp4", vf=draw("Promocao valida somente hoje", 36, **kw)), "text")


def test_title_on_black_is_not_a_black_defect(folder):
    path = clip(folder, "letreiro.mp4", "color=c=black", draw("fim", 20, y="h/2", extra=""))
    review = quality.review_render(path, checks=["video"])
    assert "black_frames" not in {i["code"] for i in review["technical"]}
    assert "black_frames" in {i["code"] for i in review["artistic"]}
    assert not [c for c in quality.suggest_corrections(review) if c["code"] == "black_frames"]  # nada corta o letreiro


def test_black_scene_is_still_found(folder):
    path = clip(folder, "preto.mp4", "testsrc2", "drawbox=c=black:t=fill:enable='between(t,0.6,1.4)'")
    assert "black_frames" in codes(path, "video")


def test_sharp_art_on_the_8px_grid_is_not_compression(folder):
    path = clip(folder, "arte.mp4", vf="drawbox=x=200:y=100:w=200:h=150:c=0x909090:t=fill")
    assert "compression" not in codes(path, "video")


def test_real_blocking_is_still_found(folder):
    ff("-f", "lavfi", "-i", "mandelbrot=s=640x360:r=25", "-t", "2", "-c:v", "mpeg4", "-q:v", "31", folder / "blocos.mp4")
    assert "compression" in codes(str(folder / "blocos.mp4"), "video")


def test_non_square_pixels_are_found(folder):
    assert "pixel_aspect" in codes(clip(folder, "esticado.mp4", "testsrc2", "setsar=2/1"), "file")
    assert "pixel_aspect" not in codes(clip(folder, "quadrado.mp4", "testsrc2", "setsar=1"), "file")


@pytest.mark.parametrize("name", ["inteiro.mp4", "inteiro.mkv"])
def test_truncated_file_is_rejected(folder, name):
    whole = folder / name
    clip(folder, name, "testsrc2", extra=["-movflags", "+faststart"] if name.endswith("mp4") else [])
    assert "decode" not in codes(str(whole), "file")
    cut = folder / f"cortado_{name}"
    cut.write_bytes(whole.read_bytes()[: whole.stat().st_size // 2])
    assert not quality.review_render(str(cut), checks=["file"])["approved"]


def test_saturated_audio_is_found_and_clean_audio_is_not(folder):
    for name, gain, bad in (("limpo.wav", 8, False), ("saturado.wav", 30, True)):
        ff("-f", "lavfi", "-i", "sine=f=220:d=3:r=48000", "-af", f"volume={gain}dB", folder / name)
        assert ("clipping" in codes(str(folder / name), "audio")) is bad


@pytest.mark.parametrize("iterations,rounds", [(0, 3), (5, 4)])  # no 4º a correção de pico chega ao piso e nada muda
def test_cycle_stops_after_two_corrections_unless_more_are_asked(folder, monkeypatch, iterations, rounds):
    """Mesmo melhorando sempre: sem pedido explícito, 1 render + 2 correções."""
    pid = projects.create_project(f"limite {iterations}")["project"]
    projects.save_timeline(pid, {"width": 640, "height": 360, "video": [{"src": "color:#305070", "duration": 1}]})
    score = itertools.count(10, 10)
    monkeypatch.setattr("omnivision.render.render", lambda *a, **k: None)
    monkeypatch.setattr("omnivision.perf.mode", lambda: {"iterations": 4})
    monkeypatch.setattr(quality, "review_render", lambda *a, **k: {"score": next(score), "artistic": [], "technical": [
        {"code": "true_peak", "severity": "baixa", "kind": "technical", "message": "pico"}]})
    result = quality.run_quality_cycle(pid, "final", iterations=iterations)
    assert len(result["rounds"]) == rounds


def test_cut_in_the_middle_of_speech_needs_the_timeline(folder):
    from synth import speech

    from omnivision.models import path_of

    if not path_of("silero-vad"):
        pytest.skip("modelo ausente: silero-vad")
    speech(folder / "voz.wav", "Hoje vamos apresentar a nossa nova promoção de verão com descontos imperdíveis para todos.")
    src = folder / "fala.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=9", "-i", folder / "voz.wav", "-af", "apad", "-t", "9", *X, "-c:a", "aac", src)
    for out, expected in ((2.0, True), (8.5, False)):
        timeline = {"width": 640, "height": 360, "video": [{"src": str(src), "in": 0, "out": out}]}
        review = quality.review_render(str(src), timeline, checks=["speech"])
        assert ("cut_word" in {i["code"] for i in review["technical"]}) is expected
