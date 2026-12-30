"""Normalização para a fala. O valor editorial original continua nas legendas."""

import re

_SMALL = ("zero um dois três quatro cinco seis sete oito nove dez onze doze treze quatorze quinze dezesseis dezessete dezoito dezenove").split()
_TENS = ("", "", "vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa")
_HUNDREDS = ("", "cento", "duzentos", "trezentos", "quatrocentos", "quinhentos", "seiscentos", "setecentos", "oitocentos", "novecentos")
# Aceita somente a notação brasileira. Um ponto final não faz parte do valor.
_BRL = re.compile(r"(?<!\w)R\$[ \t\u00a0]*(?P<whole>[0-9]{1,3}(?:\.[0-9]{3}){1,3}|[0-9]{1,12})(?:,(?P<fraction>[0-9]{2}))?(?!\w|[.,][0-9]|\s*(?:mil|milh(?:ão|ões)|bilh(?:ão|ões))\b)", re.I)


def _number(n: int) -> str:
    if n < 20:
        return _SMALL[n]
    if n == 100:
        return "cem"
    if n < 1000:
        unit, names = (10, _TENS) if n < 100 else (100, _HUNDREDS)
        q, r = divmod(n, unit)
        return names[q] + (" e " + _number(r) if r else "")
    for scale, singular, plural in ((10**9, "um bilhão", "bilhões"), (10**6, "um milhão", "milhões"), (1000, "mil", "mil")):
        if n >= scale:
            q, r = divmod(n, scale)
            prefix = singular if q == 1 else f"{_number(q)} {plural}"
            if not r:
                return prefix
            join = " e " if r < 100 or (r < 1000 and r % 100 == 0) else " "
            return prefix + join + _number(r)
    raise ValueError(n)


def _price(m: re.Match[str]) -> str:
    whole = int(m["whole"].replace(".", ""))
    fraction = int(m["fraction"] or 0)
    parts = []
    if whole or not fraction:
        unit = " real" if whole == 1 else " de reais" if whole and whole % 1_000_000 == 0 else " reais"
        parts.append(_number(whole) + unit)
    if fraction:
        parts.append(_number(fraction) + (" centavo" if fraction == 1 else " centavos"))
    return " e ".join(parts)


# "R$ 1,5 milhão": o símbolo é lido no fim, "um vírgula cinco milhão de reais"
_LARGE = re.compile(r"(?<!\w)R\$[ \t\u00a0]*([0-9]{1,3}(?:,[0-9]{1,2})?)[ \t\u00a0]*(mil|milh(?:ão|ões)|bilh(?:ão|ões))\b(?!\s+de\s+reais)", re.I)


def speak_large(text: str) -> str:
    return _LARGE.sub(lambda m: f"{m[1]} {m[2]} {'' if m[2].lower() == 'mil' else 'de '}reais", text)


def speak_prices(text: str) -> str:
    return _BRL.sub(_price, text)


def protect_prices(text: str) -> str:
    """Trata o símbolo e os algarismos como uma unidade ao quebrar títulos."""
    return _BRL.sub(lambda m: re.sub(r"[ \t\u00a0]+", "\u00a0", m[0]), text)
