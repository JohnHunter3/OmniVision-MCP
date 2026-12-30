"""O cliente MCP erra tipos com frequência: a resposta tem de dizer o que corrigir, não "erro interno"."""
import inspect

import pytest

from omnivision import ops
from omnivision.core import OmniError


@pytest.mark.parametrize("operation,params,match", [
    ("extract_text", {"path": None}, "path deve ser texto"),
    ("extract_text", {"path": ["a"]}, "veio lista"),
    ("extract_text", {"path": "a\0b.png"}, "caractere nulo"),
    ("extract_text", {}, "Parâmetros inválidos"),
    ("narrate", {"text": "oi", "speed": "rápido"}, "speed deve ser número"),
    ("mix_audio", {"tracks": "a.wav"}, "tracks deve ser lista"),
])
def test_clear_message(isolated, operation, params, match):
    with pytest.raises(OmniError, match=match):
        ops.check(operation, params)


def test_harmless_conversions():
    def fn(name: str, n: int, x: float, items: list | None = None, free=None, flag: bool = False):
        return None
    take = lambda **k: {a: ops._typed("t", a, v, ops._hints(fn).get(a)) for a, v in k.items()}
    assert take(name=2026, n="3", x="1,5", items=None, free=object, flag=True) | {"free": 0} == {
        "name": "2026", "n": 3, "x": 1.5, "items": None, "free": 0, "flag": True}
    assert take(n=3.0, x=2) == {"n": 3, "x": 2}
    assert [take(flag=v)["flag"] for v in (1, 0, "true", "false")] == [True, False, True, False]
    for wrong in ({"n": 3.5}, {"n": "3,5"}, {"items": {}}, {"flag": "sim"}, {"flag": 2}, {"name": True}):
        with pytest.raises(OmniError):
            take(**wrong)


def test_wrong_types_never_become_internal_errors(isolated):
    """Toda operação com parâmetro obrigatório anotado, chamada com lixo, só pode falhar com mensagem própria."""
    loud = []
    for name, fn in ops.FLAT.items():
        hints = ops._hints(fn)
        need = [p.name for p in inspect.signature(fn).parameters.values()
                if p.default is p.empty and p.kind is p.POSITIONAL_OR_KEYWORD and hints.get(p.name) in (str, list, dict)]
        for key in need:
            wrong = 7.5 if hints[key] is not str else ["lixo"]
            try:
                ops._typed(name, key, wrong, hints[key])
                loud.append((name, key))
            except OmniError:
                pass
    assert not loud
