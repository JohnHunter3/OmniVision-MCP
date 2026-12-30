"""Perguntas anotadas do benchmark de busca: evidência no trecho certo e ausência dita como ausência."""

import importlib.util
from pathlib import Path

from omnivision import analyze

_spec = importlib.util.spec_from_file_location(
    "perception_search", Path(__file__).parents[1] / "benchmarks" / "perception_search.py")
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


def test_annotated_questions():
    rows = bench.run()["questions"]
    assert [r["id"] for r in rows if r["answerable"] and not (r["top1"] and r["values"] is not False)] == []
    assert [r["id"] for r in rows if not r["answerable"] and r["total"]] == []


def test_screen_and_speech_values_are_both_kept(monkeypatch):
    monkeypatch.setattr(analyze, "load", lambda _: {"analysis_id": "a1", "events": bench.AD})
    hit = analyze.search("a1", "qual valor é falado quando a tela mostra a parcela?")["hits"][0]
    assert "337,30" in hit["text"]
    assert any("340 reais" in n["text"] for n in hit["nearby"])


def test_pages(monkeypatch):
    monkeypatch.setattr(analyze, "load", lambda _: {"analysis_id": "a1", "events": bench.LONG})
    r = analyze.search("a1", "parcela", limit=3, page=2)
    assert (r["total"], r["pages"], [h["t"] for h in r["hits"]]) == (120, 40, [9.0, 12.0, 15.0])
