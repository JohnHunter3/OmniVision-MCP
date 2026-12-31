"""Papel de cada valor na fala. As frases de data/ofertas.json foram escritas sem ver a regra e depois usadas para ajustá-la."""
import json
import time
from pathlib import Path

import pytest

from omnivision import campaign, offers
from omnivision.core import OmniError, content_id


def roles(text):
    return {m.value: m.role for m in offers.mentions(text) if m.role not in ("other", "percent")}


@pytest.mark.parametrize("text,want", [
    ("De setenta e nove reais e noventa centavos por quarenta e nove reais e noventa centavos.", {"79,90": "previous", "49,90": "price"}),
    ("Doze parcelas de R$ 49,90.", {"49,90": "installment"}),
    ("Doze parcelas de quarenta e nove reais e noventa centavos.", {"49,90": "installment"}),
    ("De R$ 199,90 por R$ 149,90.", {"199,90": "previous", "149,90": "price"}),
    ("Antes custava 200 reais, agora custa 150.", {"200": "previous", "150": "price"}),
    ("Era trezentos reais e passou para duzentos.", {"300": "previous", "200": "price"}),
    ("A partir de R$ 299.", {"299": "minimum"}),
    ("12x de R$ 49,90.", {"49,90": "installment"}),
    ("Doze prestações de cinquenta reais.", {"50": "installment"}),
    ("Doze mensalidades de cinquenta reais.", {"50": "installment"}),
    ("Entrada de R$ 500 e mais dez parcelas.", {"500": "entry"}),
    ("Você paga R$ 500 e o restante de R$ 700 na entrega.", {"500": "entry", "700": "remainder"}),
    ("R$ 99 por mês.", {"99": "monthly"}),
    ("R$ 1.188 por ano.", {"1188": "annual"}),
    ("Até R$ 80 no máximo.", {"80": "maximum"}),
    ("Desconto de R$ 30.", {"30": "discount"}),
    ("Não custa R$ 500, custa R$ 300.", {"500": "denied", "300": "price"}),
    ("R$ 300 à vista ou 12 parcelas de R$ 30.", {"300": "price", "30": "installment"}),
    ("Com o cupom PROMO sai por R$ 40.", {"40": "conditional"}),
    ("Na concorrência é R$ 90, aqui é R$ 70.", {"90": "elsewhere", "70": "price"}),
    ("Até 30% de desconto. Valor sujeito a reajuste.", {}),
])
def test_role_of_each_value(text, want):
    assert roles(text) == want


@pytest.mark.parametrize("text,value", [
    ("Custa R$ 1.299,90.", "1299,90"), ("Custa R$ 1,299.90.", "1299,90"), ("Custa R$1299,90.", "1299,90"),
    ("Sai por um milhão e duzentos mil reais.", "1200000"), ("Sai por R$ 1,5 milhão.", "1500000"),
    ("Sai por dois milhões de reais.", "2000000"), ("Por 49 ,90 só hoje.", "49,90"), ("Leva por vinte e nove e noventa.", "29,90"),
    ("Só noventa centavos.", "0,90"),
])
def test_ways_of_writing_a_value(text, value):
    assert roles(text) == {value: "price"}


@pytest.mark.parametrize("text", [
    "Ligue 11 98765-4321.", "Até 10/12/2026 às 18h30.", "São 24 meses de garantia.", "Custa US$ 49,90.", "Com 30% de desconto.",
    "Saldo de R$ -20.", "Por dois meses.",
])
def test_not_a_price(text):
    assert not [m for m in offers.mentions(text) if m.role == "price"]


@pytest.mark.parametrize("heard", [  # achados da revisão independente da rc3
    "Parcelado em 3x. R$ 49,90.", "Dividimos em dez vezes. São R$ 49,90.", "R$ 49,90 é o valor da primeira.",
    "Você paga R$ 49,90 agora e o resto na retirada", "R$ 49,90 é quanto você economiza", "A taxa de adesão custa R$ 49,90",
    "R$ 49,90? Não! Sessenta reais.", "R$ 49,90 foi o preço da semana passada", "R$ 49,90 é o lance inicial",
    "R$ 49,90 por dois meses, depois R$ 99,90",
])
def test_role_given_after_the_value_or_in_the_previous_sentence(heard):
    assert offers.assess("R$ 49,90", heard)["situation"] in ("ambigua", "conflitante")


@pytest.mark.parametrize("heard", [
    "R$ 49,90 a cada quinze dias.", "Quarenta e nove e noventa a cada 15 dias, na sua casa.", "De quinze em quinze dias, R$ 49,90.",
    "São R$ 49,90. A cobrança é quinzenal.", "R$ 49,90 por semana.", "Toda sexta, R$ 49,90.", "R$ 49,90, renova todo ano.",
])
def test_any_period_is_a_recurring_charge(heard):
    said = offers.assess("R$ 49,90", heard)
    assert said["situation"] == "ambigua" and said["role"] in ("valor recorrente", "valor anual") and said["evidence"]


def test_duration_and_delivery_time_are_not_a_charge():
    for heard in ("O filtro custa R$ 49,90 e dura quinze dias.", "Por R$ 49,90, com garantia de um ano.", "R$ 49,90, pão fresquinho todo dia."):
        assert offers.assess("R$ 49,90", heard)["situation"] == "confirmada", heard


@pytest.mark.parametrize("heard", [
    "Polimento por cem reais. Corrigimos riscos e manchas.", "Massagem relaxante por cem reais. Jamais você vai esquecer.",
    "Apareceu na TV, agora na loja por cem reais.", "Por cem reais, pizza gigante. Nem pensar em ficar de fora.",
    "Cem reais e o corretor de postura é seu. Corrige a sua coluna.", "Cortina por cem reais. Desisti de achar mais bonita.",
])
def test_innocent_words_do_not_deny_the_price(heard):
    assert offers.assess("R$ 100", heard)["situation"] == "confirmada"


@pytest.mark.parametrize("heard", ["Custa cem reais? Mentira. Aqui não.", "Cem reais, não, pera, errei. O certo é cento e vinte."])
def test_doubtful_denial_asks_for_review_and_never_conflicts_alone(heard):
    assert offers.assess("R$ 100", heard)["situation"] != "confirmada"


@pytest.mark.parametrize("heard", [
    "Cem reais no plano ouro.", "Cem reais pra moto, carro é outro preço.", "Cem reais de segunda a quinta.", "Cem reais o módulo.",
    "Pizza por cem reais na retirada.", "Cem reais nos três primeiros meses.",
])
def test_unknown_qualifier_next_to_the_value_is_reviewed(heard):
    assert offers.assess("R$ 100", heard)["situation"] == "ambigua"


@pytest.mark.parametrize("text", ["10 reais ", "mil e ", "era o preco ", "desconto ", "de ", "a casa custa cem reais e tem quintal "])
def test_long_speech_without_punctuation_is_fast(text):
    began = time.monotonic()
    offers.assess("R$ 10", (text * (50_000 // len(text))))
    assert time.monotonic() - began < 8


def test_rc4_phrase_sets():
    """1.180 frases escritas à mão por quem não via a regra. Todas já foram abertas: servem contra regressão, não como nota."""
    rows = json.loads((Path(__file__).parent / "data" / "ofertas_rc4.json").read_text(encoding="utf-8"))
    ok = {r["id"]: offers.assess(r["value"], r["heard"])["situation"] == "confirmada" for r in rows}
    released = [r["id"] for r in rows if ok[r["id"]] and r["expect"] == "nao"]
    blocked = [r["id"] for r in rows if not ok[r["id"]] and r["expect"] == "ok"]
    assert len(rows) == len(ok) == 1180 and len(released) <= 2 and len(blocked) <= 23, (released, blocked)


def test_large_phrase_set():
    rows = json.loads((Path(__file__).parent / "data" / "ofertas.json").read_text(encoding="utf-8"))
    ok = {r["id"]: offers.assess(r["value"], r["heard"])["situation"] == "confirmada" for r in rows}
    released = [r["id"] for r in rows if ok[r["id"]] and r["expect"] == "nao"]
    blocked = [r["id"] for r in rows if not ok[r["id"]] and r["expect"] == "ok"]
    assert len(rows) == 360 and len(released) <= 1 and len(blocked) <= 3, (released, blocked)


@pytest.mark.parametrize("value,heard,written,situation", [
    ("R$ 79,90", "De R$ 79,90 por R$ 49,90.", "Por R$ 79,90", "ambigua"),
    ("R$ 79,90", "De R$ 79,90 por R$ 49,90.", "De R$ 79,90 por R$ 49,90", "confirmada"),  # a peça já declara o papel
    ("R$ 49,90", "Doze parcelas de R$ 49,90.", "Em 12x de R$ 49,90", "confirmada"),
    ("12x de R$ 49,90", "Doze parcelas de R$ 49,90.", "", "confirmada"),
    ("R$ 49,90", "Leve tudo por R$ 49,90.", "Em 3x de R$ 49,90", "ambigua"),  # a peça diz parcela, a fala diz preço
    ("R$ 49,90", "Parcelamos em até 12 vezes. O preço é R$ 49,90.", "", "confirmada"),
    ("R$ 79,90", "O plano custa R$ 79,90.", "Era R$ 79,90", "ambigua"),  # a fala diz que ainda vale
    ("R$ 79,90", "Não custa R$ 79,90.", "", "conflitante"),
    ("R$ 79,90", "O plano custa R$ 59,90.", "", "conflitante"),
    ("R$ 79,90", "O plano é ótimo.", "", "ausente"),
    ("30 dias", "São 30 dias de garantia.", "", "confirmada"),
])
def test_situation(value, heard, written, situation):
    assert offers.assess(value, heard, written)["situation"] == situation


@pytest.fixture
def recorded(isolated, tmp_path):
    """Campanha com uma gravação de mentira cuja transcrição é dada."""
    src = tmp_path / "fala.mp4"
    src.write_bytes(b"midia")
    piece = {"id": "p", "kind": "video", "scenes": [{"text": "Por {preco}", "source": str(src), "speech": True, "in": 0, "out": 5}]}
    name = campaign.define_campaign(f"Fatos {tmp_path.name}", {"preco": "R$ 49,90"}, [piece], sources=[str(src)])["campaign"]

    def hear(text, start=1.0):
        with campaign._edit(name) as (_, c):
            c["heard"][content_id(src)] = [{"w": w, "start": start + i / 10, "end": start + i / 10 + 0.05} for i, w in enumerate(text.split())]
    return name, hear


def fact(name):
    return next(f for f in campaign.campaign_status(name)["pieces"][0]["facts"] if f["key"] == "preco")


def test_manual_confirmation_is_traceable_and_expires(recorded):
    name, hear = recorded
    assert fact(name)["situation"] == "nao_verificada"
    hear("Doze parcelas de R$ 49,90")
    got = fact(name)
    assert got["situation"] == "ambigua" and got["role"] == "valor de parcela" and "49,90" in got["evidence"][0]
    with pytest.raises(OmniError):
        campaign.confirm_fact(name, "p", "preco", by=" ")
    with pytest.raises(OmniError):
        campaign.confirm_fact(name, "p", "outro", by="Ana")
    done = campaign.confirm_fact(name, "p", "preco", by="Ana", note="é a parcela mesmo")
    assert done["was"] == "ambigua" and done["blocks"] == []
    assert fact(name)["situation"] == "confirmada_manualmente" and fact(name)["confirmation"]["by"] == "Ana"

    campaign.update_campaign(name, data={"preco": "R$ 59,90"})
    got = fact(name)
    assert got["situation"] != "confirmada_manualmente" and got["confirmation"]["valid"] is False
    campaign.update_campaign(name, data={"preco": "R$ 49,90"})
    piece = campaign._load(name)[1]["pieces"][0]
    piece["scenes"][0]["out"] = 4
    campaign.update_campaign(name, pieces=[piece])
    assert fact(name)["confirmation"]["valid"] is False  # outro corte: confirmar de novo


def test_changing_says_or_the_written_text_expires_the_confirmation(recorded):
    name, _ = recorded
    campaign.confirm_fact(name, "p", "preco", by="Ana")
    for change in ({"says": {"preco": "R$ 999,00"}}, {"caption": "Leve tudo por {preco}"}, {"title": "Só {preco}"}):
        piece = json.loads(json.dumps(campaign._load(name)[1]["pieces"][0]))
        piece["scenes"][0] |= change
        campaign.update_campaign(name, pieces=[piece], dry_run=False)
        assert fact(name)["confirmation"]["valid"] is False
        piece["scenes"][0] = {k: v for k, v in piece["scenes"][0].items() if k not in change}
        campaign.update_campaign(name, pieces=[piece])
        assert fact(name)["confirmation"]["valid"] is True


def test_approval_given_before_the_rule_is_kept_with_the_doubt_in_sight(recorded):
    name, hear = recorded
    hear("A mensalidade fica em R$ 49,90")
    d, c = campaign._load(name)
    fp = campaign._fingerprint(c, c["pieces"][0], "preview")
    done = d / "pieces" / "p" / fp
    done.mkdir(parents=True)
    (done / "done.json").write_text(json.dumps({"kind": "video", "validation": {"ok": True}, "seconds": 1}), encoding="utf-8")
    with campaign._edit(name) as (_, c):
        c["built"]["p"] = {"fingerprint": fp, "quality": "preview"}
    state = lambda: campaign.campaign_status(name)["pieces"][0]
    assert state()["status"] == "bloqueada"
    old = {"fingerprint": fp, "by": "Ana", "note": "", "simulated": False, "at": "2026-12-01T10:00:00"}
    with campaign._edit(name) as (_, c):
        c["approvals"]["p"] = old
    assert state()["approval_status"] == "aprovada" and state()["review_notes"][0].startswith("revisar:")
    with campaign._edit(name) as (_, c):
        c["approvals"]["p"] = old | {"rules": offers.RULES - 1}  # aprovada na rc3
    assert state()["approval_status"] == "aprovada" and state()["review_notes"]
    with campaign._edit(name) as (_, c):
        c["approvals"]["p"] = old | {"rules": offers.RULES}
    assert state()["status"] == "bloqueada"


def test_speech_outside_the_cut_does_not_count(recorded):
    name, hear = recorded
    hear("O plano custa R$ 49,90", start=7)
    assert fact(name)["situation"] == "ausente"


def test_undeclared_price_and_conditions_are_reported(recorded):
    name, hear = recorded
    hear("O plano custa R$ 49,90. O completo custa R$ 89,90. Valor sujeito a reajuste.")
    notes = [f.get("note") for f in campaign.campaign_status(name)["pieces"][0]["facts"]]
    assert "a fala cita um preço que não está nos dados" in notes and "ressalvas ditas na fala" in notes
    assert campaign.campaign_status(name)["pieces"][0]["blocks"] == []


def test_screen_value_is_compared(isolated):
    c = {"data": {"preco": "R$ 49,90"}, "heard": {}, "pieces": []}
    piece = {"id": "p", "scenes": [{"text": "Por {preco}", "title": "Só {preco}", "source": "color:#102030"}]}
    seen = lambda *v: {"screen": [{"scene": 1, "t": 1.0, "values": list(v), "text": "tela"}]}
    look = lambda done: [f["situation"] for f in campaign._screen_facts(c, piece, done)]
    assert look(seen("49,90")) == ["confirmada"]
    assert look(seen()) == ["nao_verificada"]
    assert look(seen("59,90")) == ["conflitante", "nao_verificada"]
    assert look(seen("49")) == ["nao_verificada", "nao_verificada"]  # centavos pequenos somem na leitura
    assert look(seen("0,90")) == ["nao_verificada", "nao_verificada"]  # "e noventa centavos" sozinho num bloco da legenda
    assert look(None) == []
    c["confirmations"] = {"p/0/tela:59,90": {"mark": campaign._mark(c, piece, 0, "tela:59,90"), "by": "Ana", "note": "", "at": ""}}
    assert look(seen("59,90"))[0] == "confirmada_manualmente"


def test_slang_amounts_are_read():
    from omnivision.offers import assess, normal
    for said, value in (("Corte de cabelo, cinquentão.", "R$ 50"), ("Banho e tosa, oitentinha, fechou.", "R$ 80"), ("Manicure e pedicure, trintão.", "R$ 30"),
                        ("O jogo de toalha tá cinquentinha e sete reais.", "R$ 57"), ("Sai por vintão no Pix.", "R$ 20")):
        assert assess(value, said)["situation"] == "confirmada", said
    assert "¤" not in normal("vinte pães, quinze minutos e dezena de ovos")
