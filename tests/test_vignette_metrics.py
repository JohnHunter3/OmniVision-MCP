"""Vinheta 3D composta sobre vídeo e métricas fictícias. Critérios fixados nas asserções."""

import json
import subprocess

import pytest

from omnivision import blender_scene as bs
from omnivision import memory, metrics, ops
from omnivision.capabilities import blender_path
from omnivision.core import OmniError

DEFINITIONS = {"conversations": "conversa qualificada (contagem)", "meetings_held": "reunião realizada (contagem)",
               "spend": "gasto de mídia (moeda)"}


def row(piece="abertura-parcela", version="v1", conversations=80, meetings=12, **extra):
    return {"origin": "ficticio", "piece": piece, "version": version, "platform": "instagram", "traffic": "organic",
            "period_start": "2026-01-01", "period_end": "2026-01-07", "timezone": "America/Sao_Paulo",
            "attribution_days": 7, "conversations": conversations, "meetings_held": meetings} | extra


def save(tmp_path, name, rows):
    path = tmp_path / name
    path.write_text(json.dumps({"definitions": DEFINITIONS, "records": rows}), encoding="utf-8")
    return str(path)


def plan(dataset, test="t1", **extra):
    variants = {"A": {"version": "abertura-parcela@v1", "value": "parcela"},
                "B": {"version": "abertura-objetivo@v1", "value": "objetivo"}}
    return metrics.plan_test(dataset, test, "meeting_rate", "abertura", variants, **{"min_sample": 50} | extra)


def test_known_arithmetic_and_reimport(tmp_path):
    source = save(tmp_path, "a.json", [row(spend=600, currency="BRL")])
    assert metrics.import_metrics(source, "arit")["added"] == 1
    again = metrics.import_metrics(source, "arit")
    assert (again["added"], again["unchanged"], again["records"]) == (0, 1, 1)
    plan("arit")
    result = metrics.compare_metrics("arit", "t1")
    a = result["arms"]["A"]
    assert (a["numerator"], a["denominator"], a["rate"]) == (12, 80, 0.15)
    assert a["cost_per_meeting"] == {"value": 50.0, "currency": "BRL"}
    assert result["verdict"] == "inconclusivo" and result["suggestion"] is None
    assert result["arms"]["B"]["rate"] is None and not result["criteria"]["before_data"]


def test_csv_revision_and_rejections(tmp_path):
    path = tmp_path / "a.csv"

    def csv(**extra):
        data = row() | extra
        path.write_text(",".join(data) + "\n" + ",".join(map(str, data.values())) + "\n", encoding="utf-8")
        return str(path)

    assert metrics.import_metrics(csv(), "csv", DEFINITIONS)["added"] == 1
    with pytest.raises(OmniError, match="revise=True"):
        metrics.import_metrics(csv(meetings_held=13), "csv", DEFINITIONS)
    assert metrics.import_metrics(csv(meetings_held=13), "csv", DEFINITIONS, revise=True)["revised"] == 1
    for bad, message in (({"telefone": "0"}, "colunas não aceitas"), ({"meetings_held": "=1+1"}, "número"),
                         ({"meetings_held": 90}, "incoerente"), ({"piece": "=cmd"}, "começar"),
                         ({"spend": 10}, "moeda"), ({"period_start": "2026-01-05", "period_end": "2026-01-09"}, "sobreposto")):
        with pytest.raises(OmniError, match=message):
            metrics.import_metrics(csv(**bad), "csv", DEFINITIONS)
    with pytest.raises(OmniError, match="Falta a definição"):
        metrics.import_metrics(csv(), "outro")
    with pytest.raises(OmniError, match="Definição diferente"):
        metrics.import_metrics(csv(), "csv", DEFINITIONS | {"conversations": "toda mensagem"})


def test_suggestion_needs_sample_and_confirmation(tmp_path):
    plan("sug")
    plan("sug", "exigente", min_sample=5000)
    rows = [row(conversations=400, meetings=40), row("abertura-objetivo", conversations=400, meetings=100)]
    metrics.import_metrics(save(tmp_path, "b.json", rows), "sug")
    result = metrics.compare_metrics("sug", "t1")
    assert result["verdict"] == "diferença observada" and "não causa" in result["caution"]
    assert result["difference"]["ci95"][0] > 0
    assert metrics.compare_metrics("sug", "exigente")["verdict"] == "inconclusivo"
    suggestion = result["suggestion"]
    assert suggestion["value"] == "objetivo"
    key = suggestion["key"]
    assert not memory.recall(key, "preference", domain="teste-metricas")["total"]
    for wrong in ({"domain": "teste-metricas"}, {"confirm": True}):
        with pytest.raises(OmniError):
            metrics.confirm_suggestion("sug", "t1", suggestion["id"], **wrong)
    saved = metrics.confirm_suggestion("sug", "t1", suggestion["id"], confirm=True, domain="teste-metricas")
    assert (saved["value"], saved["scope"]) == ("objetivo", "domain:teste-metricas")
    paid = row("abertura-objetivo", conversations=400, meetings=100, period_start="2026-02-01",
               period_end="2026-02-07", traffic="paid")
    metrics.import_metrics(save(tmp_path, "c.json", [paid]), "sug")
    assert metrics.compare_metrics("sug", "t1")["verdict"] == "inconclusivo"
    with pytest.raises(OmniError, match="desatualizada"):
        metrics.confirm_suggestion("sug", "t1", suggestion["id"], confirm=True, domain="teste-metricas")


def test_registered():
    assert set(ops.REGISTRY["metrics"]) == {"import_metrics", "plan_test", "compare_metrics", "confirm_suggestion"}
    assert "vignette_over" in ops.REGISTRY["blender"]


@pytest.mark.skipif(not blender_path(), reason="Blender não instalado")
def test_vignette_over_video(tmp_path):
    base = tmp_path / "base.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=270x480:r=10:d=2", "-f", "lavfi",
                    "-i", "sine=d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(base)],
                   check=True)
    original = base.read_bytes()
    args = {"text": "AEVUM", "start": 0.5, "duration": 1.0, "camera": {"preset": "orbit", "amount": 12, "lens": 50},
            "samples": 8}
    out = bs.vignette_over(str(base), **args)
    assert (out["size"], out["frames"], out["vignette_frames"], out["audio"]) == ([270, 480], 20, 10, 1)
    assert out["alpha_range"][0] < 10 and out["alpha_range"][1] > 245 and out["empty_frames"] == 0
    assert out["composite_check"]["outside_vs_base"] <= 3 and out["composite_check"]["inside_vs_vignette"] <= 8
    assert out["camera"] == {"preset": "orbit", "amount": 12.0, "lens": 50.0} and not out["reused"]
    assert base.read_bytes() == original
    assert bs.vignette_over(str(base), **args)["reused"]
    assert not bs.vignette_over(str(base), **args, colors=["#101018", "#33cc88"])["reused"]
    print("MEDIDO", json.dumps(out))
    with pytest.raises(OmniError, match="termine"):
        bs.vignette_over(str(base), "x", start=1.5, duration=1.0)
    with pytest.raises(OmniError, match="camera.amount"):
        bs.vignette_over(str(base), "x", camera={"preset": "orbit", "amount": 180})
