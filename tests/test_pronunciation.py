"""Nomes, siglas e versões na fala; o texto escrito não muda."""
import numpy as np
import pytest

from omnivision import voice


@pytest.mark.parametrize("text,said", [
    ("ChatGPT, Claude e GitHub", "chat gê pê tê, Clôde e guít hãb"),
    ("FFmpeg e Kdenlive", "éfe éfe eme pegue e quêi den laive"),
    ("Versão 5.0", "Versão cinco ponto zero"),
    ("5.0.0", "cinco ponto zero ponto zero"),
    ("5.0.0rc3 ou 5.0.0-RC2", "cinco ponto zero ponto zero érre cê três ou cinco ponto zero ponto zero érre cê dois"),
    ("O MCP e o CPF", "O ême cê pê e o cê pê éfe"),
    ("Ela ia usar IA", "Ela ia usar i á"),
    ("Pague no PIX", "Pague no pics"),
    ("São 10 KG", "São dez KG"),
    ("BRASIL CAMPEÃO", "BRASIL CAMPEÃO"),
    ("Custa R$ 1.299,90 para 1.299 pessoas", "Custa mil duzentos e noventa e nove reais e noventa centavos para mil duzentos e noventa e nove pessoas"),
    ("OmniVision", "OmniVision"),
    ("99.9% do tempo", "noventa e nove vírgula nove por cento do tempo"),
])
def test_spoken_form(text, said):
    assert voice._spoken(text, "pt") == said


def test_custom_pronunciation_wins_and_other_languages_are_left_alone():
    assert voice._spoken("ChatGPT da Xyzzo", "pt", {"ChatGPT": "xáti", "Xyzzo": "chízo"}) == "xáti da chízo"
    assert voice._spoken("ChatGPT 5.0", "en") == "ChatGPT 5.0"
    assert voice._spoken("Hello Xyzzo", "en", {"Xyzzo": "zizo"}) == "Hello zizo"


def test_transcriber_spelling_counts_as_the_same_name():
    assert voice._heard("chat GPT no Github", "pt") == voice._heard("ChatGPT no GitHub", "pt")


def test_chosen_take_is_kept_and_a_broken_cache_is_redone(isolated):
    calls = []

    def record():
        calls.append(1)
        return np.arange(5, dtype=np.float32), 2, 0.9
    for _ in range(2):
        y, take, match = voice._kept_take("teste", record)
        assert (list(y), take, match, len(calls)) == ([0, 1, 2, 3, 4], 2, 0.9, 1)
    (voice.config().cache_dir / "content" / "voz-teste" / "tomada.npy").write_bytes(b"lixo")
    assert voice._kept_take("teste", record)[1] == 2 and len(calls) == 2


def test_soft_edges_only_touch_the_edges():
    y = voice._soft_edges(np.ones(16000, np.float32), 16000)
    assert y[0] == 0 and y[-1] == 0 and (y[100:-200] == 1).all()
    assert len(voice._soft_edges(np.ones(3, np.float32), 16000)) == 3
