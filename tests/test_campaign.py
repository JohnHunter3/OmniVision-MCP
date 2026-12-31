"""Campanha: dependências por peça, conflito com fala gravada, cancelamento/retomada, aprovação e pacote."""

import json
import shutil
from pathlib import Path

import pytest

from omnivision import assets, campaign, ops
from omnivision.core import Job, OmniError, content_id, current_job, run, tool
from omnivision.models import path_of

needs_voice = pytest.mark.skipif(path_of("tts-supertonic") is None, reason="voz não instalada")

PIECES = [
    {"id": "oferta", "kind": "video", "scenes": [{"text": "O plano custa {preco}.", "source": "color:#102030"}]},
    {"id": "marca", "kind": "video", "scenes": [{"text": "Conheça a loja de teste.", "source": "color:#301020"}]},
    {"id": "guia", "kind": "carousel", "slides": [{"title": "Preço", "text": "Só {preco}"}, "Fale com a loja"]},
]


@pytest.fixture
def clip(tmp_path):
    """Gravação sintética: cor lisa com um tom; o que ela "diz" é declarado em says."""
    path = tmp_path / "gravação.mp4"
    run([tool("ffmpeg"), "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=c=gray:s=320x568:d=2:r=24",
         "-f", "lavfi", "-i", "sine=f=300:d=2", "-shortest", "-pix_fmt", "yuv420p", str(path)])
    return str(path)


@needs_voice
def test_dependencies_conflict_approval_and_package(tmp_path, clip):
    recorded = {"id": "depoimento", "kind": "video",
                "scenes": [{"text": "Sai por {preco}.", "source": clip, "speech": True, "says": {"preco": "R$ 49,90"}}]}
    name = campaign.define_campaign("Teste entrega", {"preco": "R$ 49,90"}, [*PIECES, recorded], sources=[clip],
                                    brand={"forbidden": ["grátis"]})["campaign"]
    plan = campaign.plan_campaign(name)
    assert (plan["build"], plan["blocked"], plan["estimate_s"]) == (4, 0, None)
    with pytest.raises(OmniError):
        campaign.approve_piece(name, "oferta", "teste", simulated=True)
    original = content_id(Path(clip))
    assert len(campaign.build_campaign(name)["built"]) == 4
    status = {p["id"]: p for p in campaign.campaign_status(name)["pieces"]}
    assert status["oferta"]["approval_status"] == "aguardando" and status["oferta"]["technical"]["ok"]
    for piece in ("oferta", "marca"):
        campaign.approve_piece(name, piece, "teste", simulated=True)

    preview = campaign.update_campaign(name, data={"preco": "R$ 59,90"}, dry_run=True)
    assert [a["id"] for a in preview["affected"]] == ["oferta", "guia", "depoimento"]
    assert campaign.campaign_status(name)["data"]["preco"] == "R$ 49,90"
    changed = campaign.update_campaign(name, data={"preco": "R$ 59,90"})
    assert changed["unchanged"] == ["marca"] and changed["affected"][0]["approval_invalidated"]
    made = campaign.build_campaign(name)
    assert made["built"] == ["oferta", "guia"] and made["reused"] == ["marca"]
    assert "conflito com fala gravada" in made["blocked"]["depoimento"][0]

    out = campaign.export_campaign(name)
    assert out["included"] == ["oferta", "marca", "guia"] and "depoimento" in out["excluded"]
    moved = tmp_path / "pasta nova çã é"
    shutil.copytree(out["path"], moved)
    check = campaign.verify_campaign_package(str(moved))
    assert check["ok"], check["problems"]
    manifest = json.loads((moved / "manifesto.json").read_text(encoding="utf-8"))
    assert {p["id"]: p["approval_status"] for p in manifest["pieces"]} == {
        "oferta": "invalidada", "marca": "aprovada", "guia": "aguardando"}
    assert not any(str(Path.home()).encode() in f.read_bytes() for f in moved.rglob("*") if f.is_file())
    assert content_id(Path(clip)) == original
    (moved / "pecas/guia/slide_01.png").unlink()
    assert not campaign.verify_campaign_package(str(moved))["ok"]


def test_recording_needs_rights_and_originals_stay_out(clip):
    piece = {"id": "fala", "kind": "video",
             "scenes": [{"text": "Loja de teste.", "source": clip, "speech": True, "says": {}}]}
    name = campaign.define_campaign("Teste direitos", {"loja": "de teste"}, [piece], sources=[clip])["campaign"]
    campaign.build_campaign(name)
    with pytest.raises(OmniError, match="sem direito"):
        campaign.export_campaign(name)
    assets.declare_rights(clip, ["publicacao"])
    out = campaign.export_campaign(name)
    assert out["relink"] == 1
    assert not [f for f in Path(out["path"]).rglob("*.mp4") if content_id(f) == content_id(Path(clip))]
    Path(clip).unlink()
    assert campaign.plan_campaign(name)["pieces"][0]["blocks"] == [f"fonte ausente: {Path(clip).name}"]


@needs_voice
def test_cancel_and_resume_without_duplicates():
    name = campaign.define_campaign("Teste retomada", {"preco": "R$ 49,90"}, PIECES)["campaign"]
    job = Job()
    job.progress = lambda fraction, step: job.cancel.set() if step == "peça guia" else None
    token = current_job.set(job)
    try:
        with pytest.raises(OmniError, match="cancelado"):
            campaign.build_campaign(name)
            campaign.report(0)
    finally:
        current_job.reset(token)
    root = campaign.projects.folder(name) / "pieces"
    before = {f: content_id(f) for f in root.glob("*/*/video.mp4")}
    assert len(before) == 2
    resumed = campaign.build_campaign(name)
    assert resumed["reused"] == ["oferta", "marca"] and resumed["built"] == ["guia"]
    assert before == {f: content_id(f) for f in root.glob("*/*/video.mp4")}
    assert len(list(root.glob("*/*"))) == 3


def test_rules_and_catalogue():
    name = campaign.define_campaign("Teste regras", {"preco": "R$ 49,90"}, PIECES[2:],
                                    brand={"forbidden": ["loja"], "required": ["garantia"]})["campaign"]
    blocks = campaign.plan_campaign(name)["pieces"][0]["blocks"]
    assert blocks == ["termo proibido: loja", "falta o obrigatório: garantia"]
    with pytest.raises(OmniError, match="inexistentes"):
        campaign.update_campaign(name, pieces=[{"id": "x", "kind": "carousel", "slides": ["{nada}"]}])
    assert set(ops.describe("campaign")) == set(ops.REGISTRY["campaign"])


def test_spoken_price_forms():
    heard = "custa 49 reais e 90 centavos"
    assert campaign._value_in("R$ 49,90", heard) and campaign._value_in("R$ 49,90", "custa R$ 49,90.")
    assert not campaign._value_in("R$ 59,90", heard)


@pytest.mark.parametrize("value,heard", [
    ("R$ 49,90", "custa quarenta e nove reais e noventa centavos"),
    ("R$ 49,90", "custa 49 reais, 90 centavos."),
    ("R$ 49,90", "custa 49 reais e 90."),
    ("R$ 49,90", "custa R$ 49 e 90 centavos"),
    ("R$ 49,90", "custa R$49.90"),
    ("R$ 49,05", "são 49 reais e 5 centavos"),
    ("R$ 49,00", "são quarenta e nove reais"),
    ("R$ 0,90", "só noventa centavos"),
    ("R$ 1.337,30", "por mil trezentos e trinta e sete reais e trinta centavos"),
    ("R$ 1337,30", "por R$ 1.337,30"),
    ("R$ 2.000", "são 2 mil reais"),
])
def test_same_price_in_another_form(value, heard):
    assert campaign._value_in(value, heard)


@pytest.mark.parametrize("value,heard", [
    ("R$ 337,30", "por R$330,7,30"),
    ("R$ 37,30", "por R$ 30,37,30"),
    ("R$ 49,90", "custa quarenta e nove reais e nove centavos"),
    ("R$ 49,90", "custa 59 reais e 90 centavos"),
    ("R$ 49", "custa 49 reais e 90."),
    ("R$ 49", "custa 49 reais e 90 no pix"),
    ("R$ 49,90", "custa 49 reais e 90 dias de garantia"),
    ("R$ 90", "só 90 centavos"),
    ("R$ 2", "são 2 mil reais"),
    ("R$ 30", "entre vinte e trinta reais e 5 centavos"),
    ("R$ 7", "são 330 e sete reais"),
    ("R$ 4,990", "por R$ 4.990"),
    ("R$ 2.000", "são 2 mil e quinhentos reais"),
    ("R$ 500", "são 2 mil e quinhentos reais"),
    ("R$ 1.000", "são 2 mil reais"),
])
def test_different_or_ambiguous_price_is_still_blocked(value, heard):
    assert not campaign._value_in(value, heard)


@pytest.mark.parametrize("value,heard", [
    ("R$ 10", "com 10% de desconto"),
    ("R$ 10", "com dez por cento de desconto"),
    ("R$ 49,90", "não é R$ 49,90, é R$ 59,90."),
    ("R$ 49,90", "custa R$ 49,90, quer dizer, R$ 59,90."),
    ("R$ 49,90", "são 49 reais e 90 centavos, ou melhor, 59 reais."),
])
def test_percentage_and_retracted_price_do_not_count(value, heard):
    assert not campaign._value_in(value, heard)


@pytest.mark.parametrize("value,heard", [
    ("R$ 59,90", "não é R$ 49,90, é R$ 59,90."),
    ("R$ 59,90", "custa R$ 49,90, quer dizer, R$ 59,90."),
    ("R$ 49,90", "custa R$ 49,90, na verdade um ótimo preço."),
    ("R$ 49,90", "não é à vista: R$ 49,90."),
    ("10%", "com 10% de desconto"),
])
def test_correct_price_survives_negation_and_percentages(value, heard):
    assert campaign._value_in(value, heard)


def test_says_must_be_an_object(isolated):
    scene = {"source": "color:#102030", "text": "Por {preco}", "says": ["preco"]}
    with pytest.raises(OmniError, match="says"):
        campaign.define_campaign("Says em lista", {"preco": "R$ 79"}, [{"id": "p", "kind": "video", "format": "vertical", "scenes": [scene]}])
