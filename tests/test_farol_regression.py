"""Regressões observadas com material sintético no ensaio Farol."""
import pytest

from omnivision import analyze, campaign, render
from omnivision.core import config, content_id


def test_guard_uses_only_selected_speech(tmp_path):
    p = tmp_path / "speech.mp4"
    p.write_bytes(b"timeline unit fixture")
    rows = [{"start": 1, "end": 2, "w": "R$ 49,90"}, {"start": 13, "end": 14, "w": "R$ 59,90"}]
    c = {"data": {"price": "R$ 49,90"}, "brand": {}, "history": [], "heard": {content_id(p): rows}}
    scene = {"source": str(p), "text": "Preço {price}", "speech": True, "in": 12.2, "out": 15.4}
    piece = {"id": "teste", "kind": "video", "scenes": [scene]}
    assert campaign._problems(c, piece)[0]
    scene.update({"in": 0, "out": 2})
    assert campaign._problems(c, piece) == ([], [])


@pytest.mark.parametrize("heard", [
    "não é quarenta e nove reais e noventa centavos, é cinquenta e nove reais e noventa centavos.",
    "o preço passou de R$ 49,90 para R$ 59,90.",
    "o valor era R$ 49,90. Agora custa R$ 59,90.",
])
def test_history_is_not_the_offer(heard):
    assert not campaign._value_in("R$ 49,90", heard)
    assert campaign._value_in("R$ 59,90", heard)


@pytest.mark.parametrize("query", ["FARO", "Onde aparece FARO?", "Onde aparece a palavra FARO?"])
def test_partial_even_in_questions(monkeypatch, query):
    events = [{"t": i, "end": i + 1, "type": "texto", "text": word} for i, word in enumerate(["FARO", "FAROL"])]
    monkeypatch.setattr(analyze, "load", lambda _: {"analysis_id": "a", "events": events})
    hits = analyze.search("a", query, ["texto"])["hits"]
    assert [(e["text"], e.get("partial", False)) for e in hits] == [("FARO", False), ("FAROL", True)]


@pytest.mark.parametrize("fps", [24, 30])
def test_dissolve_has_constant_input(fps):
    tl = {"width": 320, "height": 240, "fps": fps, "video": [
        {"src": "color:#112233", "duration": 1.5},
        {"src": "color:#336677", "duration": 1.5, "transition": {"type": "dissolve", "duration": 0.5}}]}
    result = render.render(tl, config().exports_dir / f"farol_{fps}.mp4", force_cpu=True)
    assert result["frames"] == 2.5 * fps


def _speech_piece(tmp_path, rows, value, **scene):
    p = tmp_path / "speech.mp4"
    p.write_bytes(b"doubt fixture")
    c = {"data": {"price": value}, "brand": {}, "history": [], "heard": {content_id(p): rows}}
    return c, {"id": "teste", "kind": "video",
               "scenes": [{"source": str(p), "text": "Por {price}", "speech": True, **scene}]}


@pytest.mark.parametrize("heard,value,review", [
    ("São 12 vezes de R$ 49,90.", "R$ 49,90", True),
    ("São 12x de R$ 49,90 sem juros.", "R$ 49,90", True),
    ("De R$ 79,90 por R$ 49,90.", "R$ 79,90", True),
    ("De R$ 79,90 por R$ 49,90.", "R$ 49,90", False),
    ("Custa R$ 49,90 ou 12 vezes de R$ 4,99.", "R$ 49,90", False),
    ("O plano custa R$ 49,90.", "R$ 49,90", False),
])
def test_ambiguous_value_asks_for_review(tmp_path, heard, value, review):
    c, piece = _speech_piece(tmp_path, [{"start": 0, "end": 3, "w": heard}], value)
    blocks = campaign._problems(c, piece)[0]
    assert bool(blocks) is review and all(b.startswith("revisar:") for b in blocks)
    piece["scenes"][0]["says"] = {"price": value}  # a pessoa conferiu
    assert campaign._problems(c, piece)[0] == []


def test_review_is_not_asked_when_the_piece_says_the_same(tmp_path):
    c, piece = _speech_piece(tmp_path, [{"start": 0, "end": 3, "w": "12 vezes de R$ 49,90."}], "R$ 49,90")
    piece["scenes"][0]["text"] = "Em 12 vezes de {price}"
    assert campaign._problems(c, piece)[0] == []


def test_number_split_by_the_cut_asks_for_review(tmp_path):
    rows = [{"start": 0, "end": 1, "w": "R$ 49,90"}, {"start": 1.8, "end": 2.6, "w": "R$ 59,90"}]
    c, piece = _speech_piece(tmp_path, rows, "R$ 49,90", **{"in": 0, "out": 2.2})
    assert "parte a fala" in campaign._problems(c, piece)[0][0]
    piece["scenes"][0]["out"] = 1.5
    assert campaign._problems(c, piece)[0] == []


def test_voice_style_changes_only_narrated_pieces(monkeypatch, tmp_path):
    profiles = campaign.PROFILES
    narrated = {"id": "a", "kind": "video", "scenes": [{"text": "Oi.", "source": "color:#102030"}]}
    recorded = {"id": "b", "kind": "video", "scenes": [{"text": "Oi.", "source": "color:#102030", "speech": True}]}
    base = {"data": {"x": "1"}, "brand": {}, "profiles": profiles, "heard": {}, "history": []}
    natural = base | {"brand": {"voice_style": "natural"}}
    reset = base | {"brand": {"voice_style": ""}}
    mark = campaign._fingerprint
    assert mark(natural, narrated, "preview") != mark(base, narrated, "preview") == mark(reset, narrated, "preview")
    assert mark(natural, recorded, "preview") == mark(base, recorded, "preview")

    asked = []

    def narrate(text, voice, language, style):
        asked.append(style)
        wav = tmp_path / f"{len(asked)}.wav"
        wav.write_bytes(b"x")
        return {"path": str(wav), "duration_s": 1.0, "words": []}
    monkeypatch.setattr(campaign.voice, "narrate", narrate)
    (tmp_path / "assets").mkdir()
    paths = [campaign._narration(tmp_path, "Oi.", s)["path"] for s in ("", "natural", "", "natural")]
    assert asked == ["", "natural"] and paths[0] == paths[2] != paths[1] == paths[3]

    monkeypatch.setattr(campaign, "find_whisper_model", lambda: None)
    assert "modelo de transcrição" in campaign._problems(natural, narrated)[0][0]
    assert campaign._problems(base, narrated)[0] == []


def test_natural_transcribes_less_and_keeps_the_same_winner(monkeypatch, tmp_path):
    """A escolha tem de ser a mesma de transcrever as quatro tomadas e pegar a melhor."""
    np = pytest.importorskip("numpy")
    from omnivision import transcribe, voice
    for melody, match, winner, calls in (([1, 4, 3, 2], [1, 1, 1, 1], 1, 1), ([1, 4, 3, 2], [1, 0, 1, 1], 2, 2),
                                         ([1, 4, 3, 2, 9], [0, 0, 0, 0, 1], 4, 5), ([1, 1, 1, 1], [1, 1, 1, 1], 0, 1)):
        heard = []

        def fake(path, *_a, **_k):
            take = int(voice_file["y"][0])
            heard.append(take)
            return {"segments": [{"text": "bom dia" if match[take] else "outra coisa"}]}
        voice_file = {}
        monkeypatch.setattr(voice, "_write", lambda p, y, sr: voice_file.update(y=y))
        monkeypatch.setattr(voice, "_melody", lambda y, sr: (melody[int(y[0])], 0))
        monkeypatch.setattr(transcribe, "transcribe", fake)
        _, take, _ = voice._best_take(lambda seed: (np.array([seed]), 16000), "Bom dia.", 0, "pt", tmp_path / "t.wav")
        assert (take, len(heard)) == (winner, calls)


def test_quick_mode_says_what_it_did_not_read(monkeypatch):
    results = {"metadata": {"type": "video", "audio_tracks": [{}]}, "warnings": []}
    monkeypatch.setattr(analyze, "load", lambda _: {"analysis_id": "a", "mode": "quick", "events": [], "results": results})
    assert [w.split(":")[0] for w in analyze.search("a", "FAROL")["not_indexed"]] == ["ocr", "transcript"]
    monkeypatch.setattr(analyze, "load", lambda _: {"analysis_id": "a", "mode": "standard", "events": [], "results": results})
    assert "not_indexed" not in analyze.search("a", "FAROL")


@pytest.mark.parametrize("text,said", [
    ("Meta de R$ 1,5 milhão.", "Meta de um vírgula cinco milhão de reais."),
    ("São R$ 2 milhões no ano.", "São dois milhões de reais no ano."),
    ("Custa R$ 10 mil.", "Custa dez mil reais."),
])
def test_large_amounts_are_read_with_the_currency_last(text, said):
    from omnivision import voice
    assert voice._spoken(text, "pt") == said


def test_cut_number_does_not_block_speech_without_data(tmp_path):
    c, piece = _speech_piece(tmp_path, [{"start": 1.8, "end": 2.6, "w": "2026"}], "R$ 49,90", **{"in": 0, "out": 2.2})
    piece["scenes"][0]["text"] = "Depoimento da cliente"
    assert campaign._problems(c, piece)[0] == []


@pytest.mark.parametrize("read,fixed", [
    ("sÓ HOJE 50% OFF", "SÓ HOJE 50% OFF"), ("CONTATO: vIP", "CONTATO: VIP"), ("BRASIL vs ITÁLIA", "BRASIL vs ITÁLIA"),
    ("iPHONE e CDs", "iPHONE e CDs"), ("só hoje", "só hoje"), ("OmniVision", "OmniVision"), ("pH 7", "pH 7"),
])
def test_ocr_case_of_the_first_letter(read, fixed):
    from omnivision import ocr
    assert ocr._case(read) == fixed
