"""Corte de fala e reenquadramento com transcrição e detecções injetadas: nenhum modelo nem render."""
import numpy as np
import pytest

from omnivision import audio, captions, director, media, ocr, semantics, timeline

SR = 16000


def words(text: str, start: float = 1.0, dur: float = 0.3, gap: float = 0.05) -> list[dict]:
    return [{"w": w, "start": round(start + i * (dur + gap), 3), "end": round(start + i * (dur + gap) + dur, 3)}
            for i, w in enumerate(text.split())]


@pytest.fixture
def speech(monkeypatch, tmp_path, isolated):
    """Devolve talk_ranges sobre palavras injetadas; o áudio tem som exatamente onde há palavra."""
    src = tmp_path / "fala.mp4"
    src.write_bytes(b"x")

    def run(ws, segs=None, **kw):
        total = max(w["end"] for w in ws) + 1
        y = np.zeros(int(total * SR), np.float32)
        for w in ws:
            y[int(w["start"] * SR):int(w["end"] * SR)] = 0.5
        segs = segs or [(w["start"], w["end"]) for w in ws]
        monkeypatch.setattr(director, "get_metadata", lambda p: {"duration_s": total})
        monkeypatch.setattr(audio, "detect_speech", lambda p: {"segments": [{"start": a, "end": b} for a, b in segs]})
        monkeypatch.setattr(captions, "words_from", lambda p, lang=None: ws)
        monkeypatch.setattr(media, "audio_samples", lambda p, sr: y)
        return director.talk_ranges(str(src), **kw)

    return run


def kept(r: dict, w: dict) -> bool:
    return any(a <= w["start"] + 1e-3 and w["end"] <= b + 1e-3 for a, b in r["ranges"])


def test_word_crossing_the_voice_detector_edge_stays_whole(speech):
    ws = words("um dois três")
    r = speech(ws, segs=[(1.0, 1.85)])  # o detector termina no meio de "três"
    assert all(kept(r, w) for w in ws)


def test_short_word_beside_a_hesitation_is_kept(speech):
    ws = [{"w": "Não,", "start": 1.0, "end": 1.12}, {"w": "hum", "start": 1.13, "end": 1.6},
          {"w": "compre.", "start": 1.65, "end": 2.2}]
    r = speech(ws)
    assert kept(r, ws[0]) and kept(r, ws[2])


@pytest.mark.parametrize("first,second", [
    ("Isso não funciona sem internet.", "Isso funciona sem internet."),
    ("Isso funciona sem internet.", "Isso não funciona sem internet."),
    ("O plano custa dez reais.", "O plano custa doze reais."),
    ("O envio custa 50 reais.", "O envio custa 50 dólares."),
    ("O brinde vale se você comprar hoje.", "O brinde vale você comprar hoje."),
])
def test_sentences_that_differ_in_meaning_are_not_retakes(speech, first, second):
    a = words(first)
    b = words(second, start=a[-1]["end"] + 1.0)
    r = speech(a + b)
    assert all(kept(r, w) for w in a + b) and not r["removed"]


def test_real_retake_is_still_removed(speech):
    a = words("Hoje vou mostrar o produto.")
    b = words("Hoje vou mostrar o produto.", start=a[-1]["end"] + 1.0)
    r = speech(a + b)
    assert r["removed"][0]["reason"] == "tomada repetida" and not kept(r, a[0]) and all(kept(r, w) for w in b)


def test_short_pause_is_preserved(speech):
    a = words("Pense bem.")
    b = words("Agora decida.", start=a[-1]["end"] + 0.4)
    assert len(speech(a + b)["ranges"]) == 1


@pytest.mark.parametrize("phrase,pair", [("aaa bbb custa 50 reais hoje mesmo", ("50", "reais")),
                                         ("aaa bbb isso não funciona assim mesmo", ("não", "funciona")),
                                         ("aaa bbb vale só se chover muito", ("se", "chover"))])
def test_split_does_not_separate_bound_words(phrase, pair):
    ws = words(phrase, start=0.0, dur=0.5, gap=0.1)
    left, right = (next(w for w in ws if w["w"] == x) for x in pair)
    middle = (left["end"] + right["start"]) / 2
    parts = director._split_on_words({"src": "a", "in": 0.0, "out": ws[-1]["end"]}, ws, middle)
    assert not any(left["end"] - 1e-3 <= p["out"] <= right["start"] + 1e-3 for p in parts[:-1])


def _fit(ws: list[dict], target: float) -> float:
    clips = director._fit_speech([{"src": "a", "in": 0.0, "out": ws[-1]["end"]}], [("a", {"words": ws})], target)
    return clips[-1]["out"]


def test_shortening_keeps_the_caveat_with_its_claim():
    ws = words("Olá pessoal. Rende dez litros. Mas só diluído.", start=0.0)
    out = _fit(ws, ws[4]["end"] + 0.3)  # cabe até "litros.", não a ressalva
    assert out <= ws[2]["start"] and out >= ws[1]["end"]


def test_shortening_never_cuts_a_word():
    ws = words("um dois três. quatro cinco.", start=0.0, gap=0.02)
    for target in (ws[2]["end"] + 0.15, 0.8):  # fim de frase colado na próxima; nenhuma frase cabe
        out = _fit(ws, target)
        assert not any(w["start"] + 1e-3 < out < w["end"] - 1e-3 for w in ws), (target, out)


# ------------------------------------------------------------------------------ reenquadramento
def reframe(monkeypatch, tmp_path, fmt="reels", faces=(), text=(), mask=None, clips=((0.0, 3.0),), size=(1920, 1080), zoom=None):
    """faces/text: função do tempo -> caixas normalizadas [x, y, largura, altura]."""
    src = tmp_path / "cena.mp4"
    src.write_bytes(b"x")
    meta = {"type": "video", "duration_s": 30.0, "video": {"width": size[0], "height": size[1]}}
    now = [0.0]

    def frame(path, t, w):
        now[0] = t
        return np.zeros((90, 160, 3), np.uint8), t

    def fake_mask(img):
        m = np.zeros((100, 100), np.float32)
        if mask:
            x, y, w, h = mask
            m[int(y * 100):int((y + h) * 100), int(x * 100):int((x + w) * 100)] = 1
        return m

    monkeypatch.setattr(director, "get_metadata", lambda p: meta)
    monkeypatch.setattr(timeline, "get_metadata", lambda p: meta)
    monkeypatch.setattr(director, "load_frame", frame)
    monkeypatch.setattr(semantics, "faces_in", lambda img: [{"bbox": b} for b in (faces(now[0]) if faces else [])])
    monkeypatch.setattr(semantics, "subject_mask", fake_mask)
    monkeypatch.setattr(ocr, "read_image", lambda img, **kw: [{"bbox": b} for b in (text(now[0]) if text else [])])
    video = [{"src": str(src), "in": a, "out": b} | ({"zoom": [zoom, zoom]} if zoom else {}) for a, b in clips]
    return director.auto_reframe({"video": video}, fmt)["timeline"]


def shown(tl: dict, box, i: int = 0, size=(1920, 1080)) -> bool:
    """A caixa inteira aparece? Mesma conta do crop em render.py."""
    c = tl["video"][i]
    if c["fit"] != "cover":
        return True
    k = max(tl["width"] / size[0], tl["height"] / size[1]) * max(c.get("zoom", [1]))
    for axis in (0, 1):
        r = (tl["width"], tl["height"])[axis] / (size[axis] * k)
        o = c["focus"][axis] * (1 - r)
        if r < 0.97 and not (o - 0.005 <= box[axis] and box[axis] + box[axis + 2] <= o + r + 0.005):
            return False
    return True


FACE = [0.7, 0.2, 0.1, 0.2]


@pytest.mark.parametrize("fmt", ["reels", "quadrado", "youtube"])
def test_person_stays_in_frame_without_margins(monkeypatch, tmp_path, fmt):
    tl = reframe(monkeypatch, tmp_path, fmt, faces=lambda t: [FACE])
    assert shown(tl, FACE) and tl["video"][0]["fit"] == "cover"


def test_person_who_crosses_the_scene_gets_margins(monkeypatch, tmp_path):
    at = lambda t: [0.05 + 0.3 * t, 0.2, 0.1, 0.2]
    tl = reframe(monkeypatch, tmp_path, faces=lambda t: [at(t)])
    assert all(shown(tl, at(t)) for t in (0.6, 1.5, 2.4))


def test_two_people_far_apart_get_margins(monkeypatch, tmp_path):
    pair = [[0.05, 0.2, 0.1, 0.2], [0.85, 0.2, 0.09, 0.18]]
    tl = reframe(monkeypatch, tmp_path, faces=lambda t: pair)
    assert all(shown(tl, b) for b in pair)


def test_wide_product_is_not_cropped(monkeypatch, tmp_path):
    product = [0.1, 0.3, 0.8, 0.4]
    tl = reframe(monkeypatch, tmp_path, mask=product)
    assert shown(tl, product)


@pytest.mark.parametrize("line", [[0.05, 0.85, 0.9, 0.07], [0.05, 0.1, 0.2, 0.06]])
def test_on_screen_text_is_not_hidden(monkeypatch, tmp_path, line):
    tl = reframe(monkeypatch, tmp_path, faces=lambda t: [FACE], text=lambda t: [line])
    assert shown(tl, line) and shown(tl, FACE)


def test_tiny_background_text_does_not_force_margins(monkeypatch, tmp_path):
    tl = reframe(monkeypatch, tmp_path, faces=lambda t: [FACE], text=lambda t: [[0.05, 0.5, 0.04, 0.012]])
    assert tl["video"][0]["fit"] == "cover"


def test_zoom_is_dropped_when_it_would_crop_the_content(monkeypatch, tmp_path):
    line = [0.35, 0.8, 0.3, 0.06]
    tl = reframe(monkeypatch, tmp_path, text=lambda t: [line], zoom=1.16)
    assert shown(tl, line)


def test_continuous_take_does_not_jump_at_a_cut(monkeypatch, tmp_path):
    tl = reframe(monkeypatch, tmp_path, faces=lambda t: [[0.45 if t < 3 else 0.47, 0.2, 0.08, 0.2]],
                 clips=((0.0, 3.0), (3.0, 6.0)))
    assert tl["video"][0]["focus"] == tl["video"][1]["focus"]


def test_clips_starting_close_but_elsewhere_are_measured_apart(monkeypatch, tmp_path):
    at = lambda t: [0.1 if t < 3 else 0.8, 0.2, 0.08, 0.2]
    tl = reframe(monkeypatch, tmp_path, faces=lambda t: [at(t)], clips=((0.0, 2.0), (0.4, 30.0)))
    assert shown(tl, at(1), 0) and shown(tl, at(11), 1)
