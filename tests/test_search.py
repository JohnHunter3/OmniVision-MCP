"""Busca por evidência: valor exato, formas equivalentes e resposta honesta quando não há."""

import pytest

from omnivision import analyze

EVENTS = [
    {"t": 3.0, "end": 6.0, "type": "texto", "text": "Parcela R$ 337,80"},
    {"t": 12.0, "end": 14.5, "type": "texto", "text": "Parcela R$ 337,30"},
    {"t": 20.0, "end": 22.0, "type": "texto", "text": "Total R$ 1.337,30"},
    {"t": 30.0, "end": 33.0, "type": "fala", "text": "a entrada é de 400 reais e a parcela de 337 reais e 30 centavos"},
    {"t": 40.0, "end": 41.0, "type": "texto", "text": "À vista R$ 1.299,90 — Versão 17"},
]


@pytest.fixture
def data(monkeypatch):
    monkeypatch.setattr(analyze, "load", lambda _: {"analysis_id": "a1", "events": EVENTS})


def times(query, **kw):
    return [h["t"] for h in analyze.search("a1", query, **kw)["hits"]]


@pytest.mark.parametrize("query,expected", [
    ("337,30", [12.0, 30.0]),          # não casa 1.337,30 nem 337,80; a fala por extenso conta
    ("R$ 337,30", [12.0, 30.0]),
    ("1299,90", [40.0]), ("1.299,90", [40.0]),
    ("parcela 337,80", [3.0]),
    ("17", [40.0]),
    ("1299", [40.0]),                   # parte inteira acha o preço com centavos
    ("99", []), ("37", []),
    ("versao", [40.0]),                 # palavras continuam por trecho e sem acento
])
def test_exact_values(data, query, expected):
    assert times(query) == expected


def test_absent_value_lists_what_exists_without_claiming_a_match(data):
    r = analyze.search("a1", "999,99", types=["texto", "fala"])
    assert r["total"] == 0 and r["hits"] == []
    assert {v["value"] for v in r["other_values"]} >= {"337,80", "337,30", "1337,30", "1299,90"}
    assert all("t" in v and "type" in v for v in r["other_values"])


def test_other_values_only_when_a_number_was_asked_and_missed(data):
    assert "other_values" not in analyze.search("a1", "337,30")
    assert "other_values" not in analyze.search("a1", "geladeira")


def test_part_of_a_word_is_marked_and_missing_speech_is_reported(monkeypatch):
    events = [{"type": "texto", "t": 1.0, "end": 2.0, "text": "FAROL"}, {"type": "texto", "t": 3.0, "end": 4.0, "text": "FARO"}]
    results = {"warnings": ["transcript: Modelo Whisper ausente.", "objects: pulado"]}
    monkeypatch.setattr(analyze, "load", lambda _: {"analysis_id": "a1", "events": events, "results": results})
    found = analyze.search("a1", "FARO")
    assert [(h["text"], h.get("partial", False)) for h in found["hits"]] == [("FARO", False), ("FAROL", True)]
    assert found["not_indexed"] == ["transcript: Modelo Whisper ausente."]
