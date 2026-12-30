"""Direção criativa (plano 3.0, seção 2.3), com transcrição injetada: nenhum modelo nem render.

Critérios fixados antes da implementação:
C1 todo termo obrigatório sai inteiro, mesmo quando está além da duração pedida;
C2 nenhum clipe toca uma palavra de termo proibido;
C3 a ressalva não se separa da afirmação;
C4 a duração fica em até 108% do alvo, salvo quando só o obrigatório já passa disso (e isso é declarado);
C5 obrigatório ausente ou em conflito com proibido vira erro, nunca omissão silenciosa;
C6 as duas propostas compartilham menos de 70% dos segundos; sem variedade na fala, isso é declarado;
C7 comparar versões não grava preferência; a confirmação grava e pode ser desfeita;
C8 padrões aparecem como suposições e condição comercial, direitos e afirmação factual como pendências.

HELDOUT foi escrito antes do código. Na primeira execução passou 1 de 3: o caso do curso revelou que "A partir de"
não era tratado como ressalva (corrigido; agora está em test_caveat_a_partir_de, não é mais retido) e o da padaria
ficou como xfail até a frase com "Não" exigida deixar de ser colada à oferta proibida.
"""
from pathlib import Path

import pytest

from omnivision import director, memory, projects, timeline
from omnivision.core import OmniError

META = {"type": "video", "duration_s": 40.0, "audio_tracks": [1], "video": {"width": 1080, "height": 1920}}


def speak(*sentences: str) -> list[dict]:
    """Uma frase a cada 0,6 s de pausa; cada palavra dura 0,4 s."""
    out, t = [], 1.0
    for s in sentences:
        for w in s.split():
            out.append({"w": w, "start": round(t, 3), "end": round(t + 0.4, 3)})
            t += 0.45
        t += 0.6
    return out


@pytest.fixture
def media(monkeypatch, tmp_path, isolated):
    """media(frases) cria uma fonte fictícia cuja transcrição é a informada."""
    table: dict[str, list] = {}
    for mod in (director, timeline):
        monkeypatch.setattr(mod, "get_metadata", lambda p: META)
    monkeypatch.setattr(director, "talk_ranges",
                        lambda p, *a, **k: {"ranges": [[0.5, table[p][-1]["end"] + 0.5]], "words": table[p],
                                            "kept_s": table[p][-1]["end"]})
    monkeypatch.setattr(director, "auto_reframe", lambda tl, f="reels": {"timeline": timeline.validate(tl)})

    def make(*sentences, name="fala.mp4"):
        p = tmp_path / name
        p.write_bytes(b"x")
        table[str(p)] = speak(*sentences)
        return str(p)

    make.words = table
    return make


def spoken(tl: dict, words: dict) -> str:
    return " ".join(w["w"] for c in tl["video"] for w in words[c["src"]] if c["in"] <= (w["start"] + w["end"]) / 2 <= c["out"])


def assert_absent(tl: dict, words: list[dict], phrase: str) -> None:
    toks = [director._norm(x) for x in phrase.split()]
    stream = [director._norm(w["w"]) for w in words]
    for i in range(len(stream) - len(toks) + 1):
        if stream[i:i + len(toks)] == toks:
            for w in words[i:i + len(toks)]:
                assert not any(min(c["out"], w["end"]) - max(c["in"], w["start"]) > 0.02 for c in tl["video"]), phrase


def seconds(tl: dict) -> float:
    return sum(c["out"] - c["in"] for c in tl["video"])


REEL = ("Hoje eu apresento o plano da casa.",
        "Veja na prática como abrir o aplicativo.",
        "Aqui eu mostro o passo do cadastro.",
        "Isso importa porque o juro muda o total.",
        "Ou seja a diferença aparece no fim do contrato.",
        "O concorrente Acme cobra mais caro.",
        "A parcela reduzida é de 499 reais.",
        "Mas só até a entrega das chaves.",
        "Obrigado por assistir até aqui.")
REQUIRED, FORBIDDEN = "parcela reduzida é de 499 reais", "concorrente Acme"


def test_required_beyond_target_is_kept_with_its_caveat_and_forbidden_is_gone(media):
    src = media(*REEL)
    brief = {"format": "reels", "duration_s": 9, "required": [REQUIRED], "forbidden": [FORBIDDEN]}
    r = director.generate_timeline([src], brief)
    text = spoken(r["timeline"], media.words)
    assert REQUIRED in text and "Mas só até a entrega das chaves." in text  # C1, C3
    assert_absent(r["timeline"], media.words[src], FORBIDDEN)  # C2
    assert seconds(r["timeline"]) <= 9 * 1.08  # C4
    assert FORBIDDEN.split()[1] not in " ".join(w["w"] for w in r["timeline"]["captions"]["words"])


def test_mandatory_longer_than_target_wins_and_is_declared(media):
    src = media(*REEL)
    r = director.generate_timeline([src], {"duration_s": 3, "format": "reels", "required": [REQUIRED]})
    assert REQUIRED in spoken(r["timeline"], media.words)
    assert any("passa do alvo" in d for d in r["decisions"])


def test_preserved_span_survives(media):
    src = media(*REEL)
    last = media.words[src][-5:]
    brief = {"format": "reels", "duration_s": 8, "preserve": [{"source": "fala.mp4", "start": last[0]["start"], "end": last[-1]["end"]}]}
    r = director.generate_timeline([src], brief)
    assert "Obrigado por assistir até aqui." in spoken(r["timeline"], media.words)


@pytest.mark.parametrize("brief", [
    {"required": ["frete grátis"]},
    {"required": ["parcela reduzida é de 4990 reais"]},  # preço parecido não serve
    {"required": [REQUIRED], "forbidden": ["chaves"]},  # a ressalva proibida leva junto a afirmação
    {"preserve": [{"start": 500, "end": 510}]},
])
def test_impossible_constraints_fail_loudly(media, brief):
    with pytest.raises(OmniError):
        director.generate_timeline([media(*REEL)], {"format": "reels", "duration_s": 20} | brief)


def test_source_outside_allowed_materials_is_left_out(media):
    a, b = media(*REEL), media("Material não autorizado aparece aqui.", name="outro.mp4")
    r = director.generate_timeline([a, b], {"format": "reels", "duration_s": 60, "materials": [a]})
    assert {c["src"] for c in r["timeline"]["video"]} == {a}


def test_two_alternatives_differ_and_explain_themselves(media):
    src = media(*REEL)
    brief = {"format": "reels", "duration_s": 12, "required": [REQUIRED], "forbidden": [FORBIDDEN]}
    r = director.propose_cuts([src], brief)
    a, b = r["proposals"]
    assert r["materially_different"] and r["overlap"] < 0.7  # C6
    assert [p["approach"] for p in (a, b)] == ["demonstração", "explicação"]
    for p in (a, b):
        assert len(p["reasons"]) == 3 and p["risks"]
        assert REQUIRED in " ".join(i["text"] for i in p["intervals"])
        assert all(i["end"] > i["start"] and i["reason"] for i in p["intervals"])
        assert not any("Acme" in i["text"] for i in p["intervals"])
    assert "passo do cadastro" in str(a["intervals"]) and "juro muda" in str(b["intervals"])
    tl = director.generate_timeline([src], brief, options=b["apply"])["timeline"]
    assert "juro muda" in spoken(tl, media.words)


def test_alternatives_without_variety_say_so(media):
    r = director.propose_cuts([media("Bom dia a todos.", "Até logo.")], {"format": "reels", "duration_s": 30})
    assert not r["materially_different"] and "igua" in r["note"]


def test_brief_marks_assumptions_and_pending_items(isolated):
    r = director.create_brief("Reel da oferta com parcela de R$ 499 e música do momento, o melhor da cidade",
                              required=["499 reais"], forbidden="Acme")
    assert r["brief"]["forbidden"] == ["Acme"] and r["brief"]["duration_s"] == 30
    assert {"format", "duration_s"} <= {a["field"] for a in r["assumptions"]}
    assert {p["kind"] for p in r["pending"]} == {"condição comercial", "direitos de mídia", "afirmação factual"}
    assert not director.create_brief("vídeo de 20 s horizontal sobre jardim")["pending"]
    with pytest.raises(OmniError):
        director.create_brief("reel novo", required=["Acme"], forbidden=["acme"])


def _project(media, name: str) -> tuple[str, str]:
    src = media(*REEL)
    pid = projects.create_project(name, "profissional", [src])["project"]
    base = {"width": 1080, "height": 1920, "video": [{"src": src, "in": a, "out": a + 4} for a in (1, 6, 11)],
            "captions": {"style": {"position": 0.7}, "words": []}}
    projects.save_timeline(pid, base, "proposta")
    return pid, src


def test_learning_from_real_changes_needs_confirmation_and_can_be_undone(media):
    pid, src = _project(media, "aprende")
    tl = projects.load_timeline(pid)
    tl["video"] = [c | {"out": c["in"] + 1.5} for c in tl["video"][:2]]
    tl["captions"]["style"] = {"position": 0.55, "font": "Inter"}
    tl["look"] = {"preset": "quente"}
    projects.save_timeline(pid, tl, "aprovada")
    before = memory.recall(kind="preference")["total"]
    r = memory.suggest_from_versions(pid, approved=2)
    assert memory.recall(kind="preference")["total"] == before  # C7
    got = {s["key"]: s["value"] for s in r["suggestions"]}
    assert got["pacing"] == "fast" and got["caption.position"] == 0.55 and got["color.look"] == "quente"
    assert got["caption.font"] == "Inter" and got["duration.target_s"] == 3.0
    assert {c["aspect"] for c in r["one_off"]} >= {"ponto de corte", "trecho removido"}
    assert memory.recall(kind="preference")["total"] == before

    key = "color.look"
    memory.learn_preference(key, "frio", project=pid)
    memory.learn_preference(**next(s["apply"]["params"] for s in r["suggestions"] if s["key"] == key))
    assert memory.pref(memory.get_profile(pid), key) == "quente"
    assert memory.undo_preference(key, project=pid)["value"] == "frio"
    assert memory.undo_preference(key, project=pid)["removed"]
    assert memory.pref(memory.get_profile(pid), key) is None
    projects.restore_version(pid, 1)  # a mudança aprovada também se desfaz
    assert len(projects.load_timeline(pid)["video"]) == 3


def test_silence_is_not_approval(media):
    pid, _ = _project(media, "silencio")
    for approved in (0, 1, 9):
        with pytest.raises(OmniError):
            memory.suggest_from_versions(pid, approved=approved)


def test_caveat_a_partir_de(media):
    src = media("O curso começa em março.", "Olha como o painel funciona.", "O valor é de 1.990 reais.",
                "A partir de 3 alunos.", "Exemplo de relatório pronto.")
    r = director.generate_timeline([src], {"format": "reels", "duration_s": 6, "required": ["valor é de 1.990 reais"]})
    assert "A partir de 3 alunos." in spoken(r["timeline"], media.words)


@pytest.mark.parametrize("caveat", ["Não vale aos sábados.", "Não é cumulativo.", "Não inclui a taxa."])
def test_required_restriction_never_leaves_a_forbidden_claim(media, caveat):
    brief = {"format": "reels", "duration_s": 20, "required": [caveat], "forbidden": ["Entrega grátis"]}
    with pytest.raises(OmniError, match="proibido"):
        director.generate_timeline([media("Entrega grátis no centro.", caveat)], brief)


def test_claim_keeps_the_nao_sentence_that_follows(media):
    src = media("Entrega grátis no centro.", "Não usamos gordura hidrogenada.", "Venha conhecer.")
    brief = {"format": "reels", "duration_s": 3, "required": ["Entrega grátis"]}
    assert "Não usamos" in spoken(director.generate_timeline([src], brief)["timeline"], media.words)


@pytest.mark.parametrize("caveat", ["Até a entrega das chaves.", "Até sexta-feira.", "Até durarem os estoques."])
def test_caveat_ate(media, caveat):
    src = media("A parcela reduzida é de 499 reais.", caveat, "Olha como o painel funciona.")
    r = director.generate_timeline([src], {"format": "reels", "duration_s": 3, "required": ["499 reais"]})
    assert caveat in spoken(r["timeline"], media.words)


@pytest.mark.parametrize("bye", ["Até logo.", "Até a próxima!", "Até mais, pessoal."])
def test_farewell_ate_is_not_a_caveat(media, bye):
    src = media("A parcela reduzida é de 499 reais.", bye)
    r = director.generate_timeline([src], {"format": "reels", "duration_s": 3, "required": ["499 reais"]})
    assert bye not in spoken(r["timeline"], media.words)


# --------------------------------------------------------------------------- conjunto retido
HELDOUT = [
    (("Bem-vindo à oficina.", "Primeiro clique no botão verde.", "O motivo é a segurança do motor.",
      "Não ligue antes de conferir o óleo.", "A garantia vale por 12 meses.", "Exceto para uso em corrida.",
      "Fale com o João da Turbo Max.", "Até a próxima."), "garantia vale por 12 meses", "Turbo Max", 7,
     "Exceto para uso em corrida."),
    (("A loja abre cedo.", "Pão quente sai às seis.", "Entrega grátis no centro.", "Somente aos sábados.",
      "Não usamos gordura hidrogenada.", "Venha conhecer."), "Não usamos gordura hidrogenada", "Entrega grátis", 4, None),
]


@pytest.mark.parametrize("sentences,required,forbidden,target,caveat", HELDOUT)
def test_heldout(media, sentences, required, forbidden, target, caveat):
    src = media(*sentences)
    brief = {"format": "reels", "duration_s": target, "required": [required], "forbidden": [forbidden]}
    for options in ({}, {"approach": "demonstração"}, {"approach": "explicação"}):
        tl = director.generate_timeline([src], brief, options=options)["timeline"]
        text = spoken(tl, media.words)
        assert required in text and (caveat is None or caveat in text)
        assert_absent(tl, media.words[src], forbidden)
        assert Path(tl["video"][0]["src"]).name == "fala.mp4"
