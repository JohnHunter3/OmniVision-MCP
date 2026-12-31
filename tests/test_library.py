"""Biblioteca pesquisável: evidência por modalidade, direitos, fonte ausente ou alterada e índice incremental."""

import json
import os

import numpy as np
import pytest

from omnivision import assets, host, ops
from omnivision.core import OmniError, content_id, work_dir
from omnivision.store import db


def _image(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    host.write_image(path, np.full((64, 96, 3), value, np.uint8))
    return path


def _analysis(path, speech=(), screen=(), objects=()):
    """Simula o que transcrição, OCR e detector deixam no cache por conteúdo."""
    base = work_dir(content_id(path))
    seg = [{"start": a, "end": b, "text": t} for a, b, t in speech]
    (base / "transcript-t.json").write_text(json.dumps({"segments": seg}), encoding="utf-8")
    (base / "ocr-t.json").write_text(json.dumps({"texts": [{"start": a, "end": b, "text": t} for a, b, t in screen]}), encoding="utf-8")
    (base / "objects-t.json").write_text(json.dumps(
        {"frames": [{"time_s": a, "objects": [{"label": x}]} for a, x in objects]}), encoding="utf-8")


@pytest.fixture
def library(tmp_path):
    one, two = tmp_path / "um", tmp_path / "dois"
    a = _image(one / "clipe_a.png", 10)
    b = _image(two / "clipe_b.png", 200)
    _analysis(a, speech=[(12, 15, "vamos falar de imóveis na praia")], screen=[(13, 14, "PROMOÇÃO")], objects=[(13, "carro")])
    _analysis(b, speech=[(1, 2, "receita de bolo")])
    for folder in (one, two):
        assets.index_folder(str(folder))
    yield one, two, a, b
    for folder in (one, two):
        assets.forget_folder(str(folder))


def test_evidence_across_sources_and_modalities(library):
    one, two, a, b = library
    r = assets.search_content("imóveis promoção carro")
    assert r["items"][0]["path"] == str(a) and r["items"][0]["match"] == "completo"
    assert {e["modality"] for e in r["items"][0]["evidence"]} == {"fala", "texto", "objeto"}
    assert r["items"][0]["evidence"][0]["time_s"] >= 12
    assert assets.search_content("bolo")["items"][0]["path"] == str(b)
    assert assets.search_content("dinossauro submarino")["total"] == 0
    part = assets.search_content("bolo dinossauro")["items"][0]
    assert part["match"] == "parcial" and part["missing"] == ["dinossauro"]
    assert assets.search_content("bolo", folder=str(one))["total"] == 0
    assert assets.search_content("imóveis", modalities=["texto"])["total"] == 0


def test_pagination(library):
    first = assets.search_content("clipe", page_size=1)
    second = assets.search_content("clipe", page=2, page_size=1)
    assert (first["total"], first["pages"], len(second["items"])) == (2, 2, 1)
    assert first["items"][0]["path"] != second["items"][0]["path"]


def test_rights_filter_fails_closed(library):
    one, two, a, b = library
    assert assets.search_content("imóveis", use="comercial")["total"] == 0  # não declarado
    assets.declare_rights(str(one), ["comercial"], license="própria")
    assert assets.search_content("imóveis", use="comercial")["total"] == 1
    assets.declare_rights(str(a), ["pessoal"])  # o arquivo vence a pasta
    assert assets.search_content("imóveis", use="comercial")["total"] == 0
    assets.declare_rights(str(a), ["comercial"], expires="2000-01-01")
    assert assets.search_content("imóveis", use="comercial")["total"] == 0
    with pytest.raises(OmniError):
        assets.declare_rights(str(a), ["qualquer"])


def test_changed_missing_and_moved_sources(library):
    one, two, a, b = library
    assert assets.search_content("imóveis")["total"] == 1
    moved = two / "renomeado.png"
    a.rename(moved)
    gone = assets.search_content("imóveis")
    assert gone["total"] == 0 and gone["unavailable"] == [{"path": str(a), "reason": "ausente"}]
    assets.index_folder(str(two))  # religa pelo conteúdo
    assert assets.search_content("imóveis")["items"][0]["path"] == str(moved)
    _image(moved, 90)
    changed = assets.search_content("imóveis")
    assert changed["total"] == 0 and {u["reason"] for u in changed["unavailable"]} >= {"alterado"}
    assets.index_folder(str(one))
    assets.index_folder(str(two))
    assert assets.search_content("imóveis") == {"total": 0, "page": 1, "pages": 0, "items": []}


def test_forget_incremental_and_reversible_tables(library):
    one, two, a, b = library
    assert assets.index_content()["updated"] == 2
    again = assets.index_content()
    assert again["updated"] == 0 and again["segments"] == 4
    assert assets.index_folder(str(one))["unchanged"] == 1
    assets.forget_folder(str(one))
    with db() as con:
        assert con.execute("SELECT COUNT(*) FROM segments").fetchone()[0] == 1
    assert assets.search_content("imóveis")["total"] == 0
    with db() as con:  # reverter: as tabelas são derivadas e o resto do acervo continua
        for table in ("segments", "segment_state", "rights"):
            con.execute(f"DROP TABLE {table}")
    assert assets.library_status()["files"] >= 1
    assert assets.search_content("bolo")["total"] == 1


def test_symlink_outside_folder_is_not_indexed(tmp_path):
    (tmp_path / "fora.txt").write_text("segredo", encoding="utf-8")
    folder = tmp_path / "dentro"
    folder.mkdir()
    os.symlink(tmp_path / "fora.txt", folder / "atalho.txt")
    assert assets.index_folder(str(folder))["indexed"] == 0


def test_registered_and_rejects_bad_input():
    assert {"search_content", "index_content", "declare_rights"} <= set(ops.describe("library"))
    for bad in ({"query": "de o"}, {"query": "x1", "use": "venda"}, {"query": "x1", "modalities": ["rosto"]}):
        with pytest.raises(OmniError):
            ops.run("search_content", bad)
