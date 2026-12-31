"""Localização (3.4) e restauração de áudio (3.5) com mídia sintética.

Critérios fixados antes da implementação:
  C1  20 segmentos com fatos críticos, em en e es: nenhum falso alerta na tradução correta e toda alteração
      factual semeada sinalizada. HELD é o conjunto retido (fatos que não orientaram o ajuste).
  C2  corrigir o espanhol não muda a versão inglesa; mudar a origem deixa desatualizadas todas as traduções dela.
  C3  sem tradução o idioma fica pendente: nada é inventado.
  C4  locução: sem sobreposição, erro de entrada <= 100 ms, estouro informado e nunca cortado.
  R1  ruído: piso cai >= 6 dB e o erro contra a referência limpa diminui.
  R2  clipping leve: amostras achatadas caem >= 90% e o erro contra a referência diminui.
  R3  nível: trecho volta a até 2 dB do restante.
  R4  fora do intervalo as amostras são idênticas e o original não muda.
  R5  áudio limpo: nada é aplicado.
"""

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from omnivision import campaign, localize, restore, voice
from omnivision.core import OmniError, config, run, tool
from omnivision.models import path_of

needs_voice = pytest.mark.skipif(path_of("tts-supertonic") is None, reason="voz não instalada")
SR = 48000

# (origem, inglês, espanhol, mutações em inglês que precisam ser sinalizadas)
DEV = [
    ("O plano custa R$ 337,30.", "The plan costs R$ 337.30.", "El plan cuesta R$ 337,30.",
     ["The plan costs R$ 373.30.", "The plan costs $337.30."]),
    ("Oferta válida até 12/03.", "Offer valid until March 12.", "Oferta válida hasta el 12 de marzo.",
     ["Offer valid until December 3."]),
    ("Entrada de R$ 1.500,00.", "Down payment of BRL 1,500.00.", "Entrada de 1.500 reales.",
     ["Down payment of BRL 1.500."]),
    ("Parcele em 12x sem juros.", "Pay in 12 installments with no interest.", "Paga en 12 cuotas sin intereses.",
     ["Pay in 10 installments with no interest.", "Pay in 12 installments with interest."]),
    ("Desconto de 15% à vista.", "15% off when paid upfront.", "15% de descuento al contado.",
     ["50% off when paid upfront."]),
    ("Atendemos das 9h às 18h30.", "Open from 9 a.m. to 6:30 p.m.", "Atendemos de 9:00 a 18:30.",
     ["Open from 9 a.m. to 6:00 p.m."]),
    ("A área tem 45 m².", "The area is 45 m².", "El área tiene 45 m².", ["The area is 54 m².", "The area is 45 km."]),
    ("Garantia de dois anos.", "Two-year warranty.", "Garantía de dos años.", ["Ten-year warranty."]),
    ("Não cobramos taxa.", "We do not charge a fee.", "No cobramos tasa.", ["We charge a fee."]),
    ("A partir de R$ 89,90 por mês.", "From R$ 89.90 per month.", "Desde R$ 89,90 por mes.",
     ["R$ 89.90 per month.", "From R$ 89.90 per week, 2 times."]),
]
HELD = [
    ("Mensalidade de R$ 2.049,05.", "Monthly fee of R$ 2,049.05.", "Cuota mensual de R$ 2.049,05.",
     ["Monthly fee of R$ 2,049.50."]),
    ("Inscrições até 7 de agosto de 2027.", "Sign up until August 7, 2027.",
     "Inscripciones hasta el 7 de agosto de 2027.", ["Sign up until August 7, 2026."]),
    ("Peso máximo de 3,5 kg.", "Maximum weight of 3.5 kg.", "Peso máximo de 3,5 kg.", ["Maximum weight of 35 kg."]),
    ("Entrega em 48h.", "Delivery within 48 hours.", "Entrega en 48 horas.", ["Delivery within 24 hours."]),
    ("São vinte e cinco vagas.", "There are twenty-five spots.", "Son veinticinco plazas.",
     ["There are thirty-five spots."]),
    ("Sem fidelidade.", "No commitment.", "Sin permanencia.", ["Commitment required."]),
    ("Grátis para os primeiros 100 clientes.", "Free for the first 100 customers.",
     "Gratis para los primeros 100 clientes.", ["For the first 100 customers."]),
    ("Juros de 0,99% ao mês.", "Interest of 0.99% per month.", "Interés del 0,99% al mes.",
     ["Interest of 99% per month."]),
    ("O curso dura 6 meses.", "The course lasts 6 months.", "El curso dura 6 meses.",
     ["The course lasts 6 weeks."]),
    ("Somente 500 ml por unidade.", "Only 500 ml per unit.", "Solo 500 ml por unidad.", ["Only 500 l per unit."]),
]


@pytest.mark.parametrize("cases", [DEV, HELD], ids=["ajuste", "retido"])
def test_facts_no_false_alarm_and_every_change_flagged(cases):
    false, missed, mutations = [], [], 0
    for src, en, es, bad in cases:
        false += [(lang, t, f) for lang, t in (("en", en), ("es", es)) if (f := localize.check_text(src, t, lang))]
        for t in bad:
            mutations += 1
            if not localize.check_text(src, t, "en"):
                missed.append((src, t))
    assert not false and not missed and mutations >= 10


def test_protected_and_glossary():
    gloss = {"carta de crédito": {"en": "credit letter"}}
    codes = {f["code"] for f in localize.check_text("A carta de crédito da Acme.", "The letter from them.", "en",
                                                     ["Acme"], gloss)}
    assert codes == {"termo", "glossario"}


def _segments():
    return [{"id": "s1", "start": 0.0, "end": 3.5, "text": "O plano custa R$ 337,30."},
            {"id": "s2", "start": 3.5, "end": 7.0, "text": "Sem taxa de adesão.", "speaker": "S2"},
            {"id": "s3", "start": 7.0, "end": 8.0, "text": "Fale conosco.", "kind": "tela"}]


EN = {"s1": "The plan costs R$ 337.30.", "s2": "No sign-up fee.", "s3": "Talk to us."}
ES = {"s1": "El plan cuesta R$ 337,30.", "s2": "Sin cuota de alta.", "s3": "Habla con nosotros."}


def test_pending_versions_and_source_change():
    loc = localize.define_localization("loc estado", _segments(),
                                       glossary={"Fale conosco.": {"en": "Talk to us."}})["localization"]
    status = localize.localization_status(loc)
    assert status["languages"]["en"]["pending"] == ["s1", "s2"]  # s3 veio do glossário
    assert status["languages"]["es"]["pending"] == ["s1", "s2", "s3"]
    blocked = localize.build_localization(loc, dub=False)
    assert not blocked["built"] and set(blocked["blocked"]) == {"en", "es"}
    localize.set_translations(loc, "en", EN)
    localize.set_translations(loc, "es", ES)
    first = localize.build_localization(loc, dub=False)["built"]
    en, es = Path(first["en"]["folder"]), Path(first["es"]["folder"])
    before = (en / "legendas.srt").read_bytes()
    assert "337.30" in before.decode() and (en / "legendas.vtt").is_file() and (en / "glossario.json").is_file()
    localize.set_translations(loc, "es", {"s2": "Sin tasa de inscripción."})
    second = localize.build_localization(loc, dub=False)
    assert second["reused"] == ["en"] and list(second["built"]) == ["es"] and es.is_dir()
    changed = localize.update_source(loc, {"s1": "O plano custa R$ 347,30."})
    assert changed["outdated"] == {"en": ["s1"], "es": ["s1"]}
    status = localize.localization_status(loc)
    assert status["languages"]["en"]["stale"] == ["s1"] and status["history"][-1]["old"].endswith("337,30.")
    assert (en / "legendas.srt").read_bytes() == before
    wrong = localize.set_translations(loc, "en", {"s1": "The plan costs R$ 337.30."})
    assert wrong["flags"]["s1"][0]["code"] == "valor"
    with pytest.raises(OmniError):  # divergência de valor não se aprova
        localize.approve_translations(loc, "en", "revisor", ["s1"], "aceito")
    assert "en" in localize.build_localization(loc, ["en"], dub=False)["blocked"]


def test_rejects_bad_input():
    for bad in ([], [{"id": "a", "start": 1, "end": 1, "text": "x"}], _segments() + [_segments()[0]]):
        with pytest.raises(OmniError):
            localize.define_localization("loc ruim", bad)
    loc = localize.define_localization("loc idioma", _segments())["localization"]
    with pytest.raises(OmniError):
        localize.set_translations(loc, "fr", {"s1": "x"})
    with pytest.raises(OmniError):
        localize.set_translations(loc, "en", {"zz": "x"})


@needs_voice
def test_dubbed_video_timing_and_overflow():
    src = config().studio_dir.parent / "fundo_loc.mp4"
    src.parent.mkdir(parents=True, exist_ok=True)
    run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i", "color=c=navy:s=360x640:r=24:d=8",
         "-pix_fmt", "yuv420p", str(src)])
    loc = localize.define_localization("loc voz", _segments(), video=str(src))["localization"]
    localize.set_translations(loc, "en", EN)
    made = localize.build_localization(loc, ["en"], voices={"S2": "M1"})["built"]["en"]
    assert made["dub"]["status"] == "completa", made["dub"]
    assert made["dub"]["overlaps"] == 0 and made["dub"]["max_sync_error_ms"] <= 100
    assert Path(made["folder"], "video.mp4").is_file() and Path(made["folder"], "voz.wav").is_file()
    assert made["validation"]["ok"]
    assert json.loads(Path(made["folder"], "timeline.json").read_text(encoding="utf-8"))["fps"] == 24
    print("DUB", json.dumps(made["dub"]))
    long = "The plan costs R$ 337.30, and you can read every single detail of it carefully before you decide."
    localize.set_translations(loc, "en", {"s1": long + " Take all the time that you need to think about it."})
    over = localize.build_localization(loc, ["en"])["built"]["en"]
    assert over["dub"]["status"] == "estouro" and over["dub"]["overflow"][0]["id"] == "s1"
    assert not Path(over["folder"], "voz.wav").exists() and Path(over["folder"], "legendas.srt").is_file()
    assert "think about it" in Path(over["folder"], "legendas.srt").read_text(encoding="utf-8").replace("\n", " ")


@needs_voice
def test_campaign_price_change_marks_every_language():
    made = campaign.define_campaign("loc campanha", {"preco": "R$ 49,90"}, [{"id": "v1", "kind": "video", "scenes": [
        {"text": "Plano por {preco}.", "title": "Só {preco}", "source": "color:#102030"}]}])["campaign"]
    assert campaign.build_campaign(made)["built"] == ["v1"]
    loc = localize.define_localization("loc da campanha", campaign_name=made, piece="v1")["localization"]
    for lang, texts in (("en", {"c1": "Plan for R$ 49.90.", "t1": "Only R$ 49.90"}),
                        ("es", {"c1": "Plan por R$ 49,90.", "t1": "Solo R$ 49,90"})):
        assert localize.set_translations(loc, lang, texts)["ready"]
    old = Path(localize.build_localization(loc, ["en"], dub=False)["built"]["en"]["folder"])
    assert (old / "video.mp4").is_file()
    campaign.update_campaign(made, data={"preco": "R$ 59,90"})
    status = localize.localization_status(loc)["languages"]
    assert status["en"]["stale"] == status["es"]["stale"] == ["c1", "t1"]
    assert set(localize.build_localization(loc)["blocked"]) == {"en", "es"} and (old / "video.mp4").is_file()
    with pytest.raises(OmniError):
        localize.update_source(loc, {"c1": "x"})


def test_spoken_forms_for_voice():
    assert localize.spoken("R$ 337.30", "en") == "three hundred thirty-seven reais and thirty centavos"
    assert localize.spoken("R$ 1.021,00 y 15%", "es") == "mil veintiún reales y quince por ciento"


# ------------------------------------------------------------------------------------- restauração
def _speechlike(seed: int, seconds: float = 9.0) -> np.ndarray:
    """Sílabas harmônicas com pausas: tem referência limpa e não depende de modelo."""
    rng = np.random.default_rng(seed)
    y, t = np.zeros(int(seconds * SR)), 0.1
    while t < seconds - 0.5:
        n = int(rng.uniform(0.15, 0.35) * SR)
        x = np.arange(n) / SR
        f0 = rng.uniform(100, 220)
        syllable = sum(np.sin(2 * np.pi * f0 * k * x) / k for k in range(1, 8)) * np.hanning(n)
        i = int(t * SR)
        y[i:i + n] += syllable[:len(y) - i]
        t += n / SR + rng.uniform(0.08, 0.3)
    return (0.3 * y / np.abs(y).max()).astype(np.float32)


def _error_db(ref, got, a=3 * SR, b=6 * SR):
    return 10 * np.log10(np.mean((got[a:b] - ref[a:b]) ** 2) / np.mean(ref[a:b] ** 2) + 1e-12)


def _damage(kind: str, seed: int, strength: float):
    clean = _speechlike(seed)
    bad, part = clean.copy(), slice(3 * SR, 6 * SR)
    if kind == "noise":
        bad[part] += (np.random.default_rng(seed + 1).standard_normal(3 * SR) * strength).astype(np.float32)
    elif kind == "clip":
        limit = np.quantile(np.abs(clean[part]), 1 - strength)
        bad[part] = np.clip(clean[part], -limit, limit)
    elif kind == "level":
        bad[part] *= strength
    return clean, bad


def _case(tmp_path, kind, seed, strength):
    clean, bad = _damage(kind, seed, strength)
    src = tmp_path / f"{kind}_{seed}.wav"
    sf.write(src, bad, SR, "PCM_24")
    bad = sf.read(src, dtype="float32")[0]
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    out = restore.restore_audio(str(src), 3.0, 6.0)
    assert hashlib.sha256(src.read_bytes()).hexdigest() == sha
    return clean, bad, out


# (tipo, semente, intensidade): o primeiro de cada tipo orientou o ajuste, o segundo é retido
@pytest.mark.parametrize("seed,strength", [(1, 0.008), (41, 0.004)], ids=["ajuste", "retido"])
def test_noise(tmp_path, seed, strength):
    clean, bad, out = _case(tmp_path, "noise", seed, strength)
    got = sf.read(out["path"], dtype="float32")[0]
    drop = out["before"]["noise_db"] - out["after"]["noise_db"]
    print("NOISE", seed, round(drop, 1), round(_error_db(clean, bad), 1), round(_error_db(clean, got), 1))
    assert drop >= 6 and _error_db(clean, got) < _error_db(clean, bad)
    assert np.array_equal(got[:3 * SR], bad[:3 * SR]) and np.array_equal(got[6 * SR:], bad[6 * SR:])


@pytest.mark.parametrize("seed,strength", [(2, 0.02), (42, 0.035)], ids=["ajuste", "retido"])
def test_clipping(tmp_path, seed, strength):
    clean, bad, out = _case(tmp_path, "clip", seed, strength)
    got = sf.read(out["path"], dtype="float32")[0]
    before, after = out["before"]["clipped_pct"], out["after"]["clipped_pct"]
    print("CLIP", seed, before, after, round(_error_db(clean, bad), 1), round(_error_db(clean, got), 1))
    assert after <= before * 0.1 and _error_db(clean, got) < _error_db(clean, bad)
    assert np.array_equal(got[:3 * SR], bad[:3 * SR]) and np.array_equal(got[6 * SR:], bad[6 * SR:])


@pytest.mark.parametrize("seed,strength", [(3, 0.25), (43, 2.2)], ids=["ajuste", "retido"])
def test_level(tmp_path, seed, strength):
    _, _, out = _case(tmp_path, "level", seed, strength)
    print("LEVEL", seed, out["before"]["level_offset_db"], out["after"]["level_offset_db"])
    assert abs(out["after"]["level_offset_db"]) <= 2


@pytest.mark.parametrize("seed", [4, 44], ids=["ajuste", "retido"])
def test_clean_control_is_left_alone(tmp_path, seed):
    _, _, out = _case(tmp_path, "clean", seed, 0)
    assert out["path"] is None and not out["applied"]


def test_heavy_clipping_is_not_promised(tmp_path):
    _, _, out = _case(tmp_path, "clip", 5, 0.4)
    assert not any(s["step"] == "declip" for s in out["applied"])
    assert any(s["step"] == "declip" for s in out["rejected"])


@needs_voice
def test_restores_synthetic_speech_and_keeps_video(tmp_path):
    spoken = voice.narrate("Esta é uma frase de teste. Agora vem a segunda frase. E por fim a terceira.", voice="F2")
    y, sr = sf.read(spoken["path"], dtype="float32")
    b = spoken["blocks"][1]
    a, z = int(b["start"] * sr), int(b["end"] * sr)
    bad = y.copy()
    bad[a:z] += (np.random.default_rng(9).standard_normal(z - a) * 0.008).astype(np.float32)
    wav, mp4 = tmp_path / "fala.wav", tmp_path / "fala.mp4"
    sf.write(wav, bad, sr, "PCM_24")
    run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x240:r=24",
         "-i", str(wav), "-shortest", "-c:a", "aac", "-pix_fmt", "yuv420p", str(mp4)])
    out = restore.restore_audio(str(mp4), b["start"], b["end"])
    print("SPEECH", out["before"]["noise_db"], out["after"]["noise_db"], out["cost_s_per_min"])
    assert out["before"]["noise_db"] - out["after"]["noise_db"] >= 6 and Path(out["video"]).is_file()
