"""Prepara a fala para o modelo de preço: troca a quantia em questão e as outras por marcas, no texto original.

O modelo julga só o papel do valor na frase; se o valor foi dito ou não quem decide é `offers`, comparando números.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from .memory import fold
from .offers import NUMBER, canon, normal

TARGET, OTHER = "[unused1]", "[unused2]"
_TOKEN = re.compile(rf"[¤%]?{NUMBER}|\w+|[^\w\s]")


def marked(text: str, value: str) -> list[str]:
    """Uma versão do texto para cada vez que `value` (grafia de `canon`) aparece como quantia em dinheiro."""
    words = [(m.start(), m.end()) for m in _TOKEN.finditer(text)]
    plain = ["eh" if text[a:b] in "éÉ" else fold(text[a:b]) for a, b in words]  # como `normal` escreve o verbo
    read = _TOKEN.findall(normal(text))
    spans: list[tuple[int, int, bool]] = []  # palavras do original que viraram quantia, e se é a procurada
    for op, a1, a2, b1, b2 in SequenceMatcher(None, plain, read, autojunk=False).get_opcodes():
        if op == "equal":
            spans += [(a1 + k, a1 + k + 1, canon(read[b1 + k]) == value) for k in range(a2 - a1)
                      if canon(read[b1 + k]) == value and read[b1 + k][0].isdigit()]
            continue
        money = [t for t in read[b1:b2] if t[0] == "¤" or t[0].isdigit() and canon(t) == value]
        if not money or a1 == a2:
            continue
        # duas quantias coladas ("de cem por oitenta" não cai aqui): divide o trecho em partes iguais
        step = (a2 - a1) / len(money)
        spans += [(a1 + round(k * step), max(a1 + round((k + 1) * step), a1 + round(k * step) + 1),
                   canon(t.lstrip("¤")) == value) for k, t in enumerate(money)]
    out = []
    for i, (_, _, wanted) in enumerate(spans):
        if not wanted:
            continue
        parts, at = [], 0
        for j, (a, b, _) in enumerate(spans):
            start, end = words[a][0], words[min(b, len(words)) - 1][1]
            if start < at:
                continue
            parts += [text[at:start], f" {TARGET if j == i else OTHER} "]
            at = end
        out.append(re.sub(r"\s+", " ", "".join(parts) + text[at:]).strip())
    return out
