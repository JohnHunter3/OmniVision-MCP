"""Moeda e valor não podem cair em linhas diferentes no título, na legenda nem na arte."""

import pytest

from omnivision import captions, design


@pytest.mark.parametrize("width", [9, 11, 12, 14])
def test_title_keeps_currency_with_value(width):
    lines = [line.replace("\xa0", " ") for line in captions._wrap("Completo R$ 337,80", width)]
    assert any("R$ 337,80" in line for line in lines), lines


def test_caption_break_never_after_the_currency_symbol():
    words = [{"w": w} for w in ["plano", "completo", "R$", "337,80"]]
    assert captions._break(words, 12, 2) != [3]


def test_artwork_keeps_currency_with_value():
    lines = design._wrap("Plano completo por R$ 337,80 hoje", "DejaVu Sans", 700, 40, 320.0)
    assert lines and any("R$ 337,80" in line for line in lines), lines
