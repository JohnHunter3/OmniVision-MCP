"""Modelo local que diz se um valor falado é o preço da oferta (BERTimbau ajustado, ONNX int8, roda na CPU).

É opcional (`omnivision models install price-role`). Ele só julga o papel do valor na frase. Se o valor foi mesmo dito, e com
quais números, quem decide continua sendo `offers`, por comparação exata: o modelo nunca vê nem altera o número.
"""

from __future__ import annotations

import functools
import re

import numpy as np

from . import models
from .core import config
from .price_text import TARGET, marked

NAME = "price-role"
MAX_TOKENS = 96  # duas ou três frases em volta do valor


@functools.lru_cache(maxsize=1)
def _load(folder: str):
    from pathlib import Path

    import onnxruntime as ort
    from tokenizers import Tokenizer
    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, config().threads)
    options.log_severity_level = 3
    session = ort.InferenceSession(str(Path(folder) / "price_role.onnx"), options, providers=["CPUExecutionProvider"])
    return session, Tokenizer.from_file(str(Path(folder) / "tokenizer.json"))


def available() -> bool:
    return models.path_of(NAME) is not None


def _window(text: str) -> str:
    """Numa fala longa, só as frases em volta do valor: o treino foi com falas curtas, e o resto não muda o papel."""
    if len(text) <= 260:
        return text
    at = text.index(TARGET)
    start, end = max(0, at - 160), min(len(text), at + len(TARGET) + 120)
    head = re.search(r"[.!?;]\s", text[start:at]) if start else None
    tail = [m.end() for m in re.finditer(r"[.!?;](?=\s|$)", text[at:end])]
    return text[start + head.end() if head else start:at + tail[-1] if tail else end].strip()


def probability(text: str, value: str) -> float | None:
    """Chance (0 a 1) de `value` ser o preço em alguma das vezes que foi dito. None sem o modelo ou sem o valor na fala."""
    folder = models.path_of(NAME)
    versions = marked(text, value) if folder else []
    if not versions:
        return None
    session, tokenizer = _load(str(folder))
    target, best = tokenizer.token_to_id(TARGET), 0.0
    for version in versions[-8:]:
        ids = tokenizer.encode(_window(version)).ids
        if len(ids) > MAX_TOKENS:
            at = ids.index(target)
            start = max(0, min(at - MAX_TOKENS * 2 // 3, len(ids) - MAX_TOKENS))
            ids = ids[start:start + MAX_TOKENS]
        feed = {"ids": np.array([ids], np.int64), "mask": np.ones((1, len(ids)), np.int64), "at": np.array([ids.index(target)], np.int64)}
        best = max(best, float(1 / (1 + np.exp(-session.run(None, feed)[0].reshape(-1)[0]))))
    return best
