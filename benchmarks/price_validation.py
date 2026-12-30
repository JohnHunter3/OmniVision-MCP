"""Conjunto reservado para a conferência de preço falado: valores sorteados e formas geradas aqui, sem olhar a regra.

Mede acerto, bloqueio falso (mesmo valor recusado) e erro liberado (valor diferente aceito). Uso:
`python benchmarks/price_validation.py`; sai com 1 se algum valor diferente for liberado.
"""

import json
import random
import sys

from omnivision.campaign import _value_in

UNITS = ("zero um dois três quatro cinco seis sete oito nove dez onze doze treze quatorze quinze dezesseis dezessete "
         "dezoito dezenove").split()
TENS = "_ _ vinte trinta quarenta cinquenta sessenta setenta oitenta noventa".split()
HUNDREDS = "_ cento duzentos trezentos quatrocentos quinhentos seiscentos setecentos oitocentos novecentos".split()


def words(n: int) -> str:
    if n < 20:
        return UNITS[n]
    if n < 100:
        return TENS[n // 10] + (f" e {UNITS[n % 10]}" if n % 10 else "")
    if n == 100:
        return "cem"
    if n < 1000:
        return HUNDREDS[n // 100] + (f" e {words(n % 100)}" if n % 100 else "")
    head = "mil" if n // 1000 == 1 else f"{words(n // 1000)} mil"
    rest = n % 1000
    return head + (f"{' e' if rest < 100 or not rest % 100 else ''} {words(rest)}" if rest else "")


def written(reais: int, cents: int) -> str:
    return f"R$ {reais:,}".replace(",", ".") + (f",{cents:02d}" if cents else "")


def heard_forms(reais: int, cents: int) -> list[str]:
    figure, spoken = written(reais, cents), f"{words(reais)} reais" + (f" e {words(cents)} centavos" if cents else "")
    digits = f"{reais} reais" + (f" e {cents} centavos" if cents else "")
    return [f"o plano sai por {figure} no pix.", f"o plano sai por {spoken}.", f"o plano sai por {digits}."]


def others(reais: int, cents: int, rng: random.Random) -> list[tuple[int, int]]:
    swapped = int(str(reais)[::-1]) if str(reais) != str(reais)[::-1] else reais + 1
    pairs = [(reais + 1, cents), (reais + 10, cents), (swapped or 1, cents), (reais, (cents + 1) % 100),
             (reais, (cents + 10) % 100), (reais * 1000, cents), (rng.randint(1, 9999), rng.randint(0, 99))]
    return [p for p in pairs if p != (reais, cents) and 0 < p[0] < 1_000_000]


def run(cases: int = 300, seed: int = 5001) -> dict:
    rng = random.Random(seed)
    same = different = 0
    false_blocks, released = [], []
    for _ in range(cases):
        reais = rng.choice([rng.randint(1, 99), rng.randint(100, 999), rng.randint(1000, 9999)])
        cents = rng.choice([0, 0, rng.randint(1, 9), rng.randint(10, 99)])
        value = written(reais, cents)
        for heard in heard_forms(reais, cents):
            same += 1
            if not _value_in(value, heard):
                false_blocks.append([value, heard])
        for wrong in others(reais, cents, rng):
            for heard in heard_forms(*wrong):
                different += 1
                if _value_in(value, heard):
                    released.append([value, heard])
    # contexto: o valor aprovado aparece, mas a frase diz outra coisa. Parcelas seguem aceitas: a regra não lê condições.
    context = [("R$ 49,90", "não é R$ 49,90, é R$ 59,90."), ("R$ 49,90", "custa R$ 49,90, quer dizer, R$ 59,90."),
               ("R$ 49,90", "são 12 vezes de R$ 49,90."), ("R$ 10", "com 10% de desconto.")]
    return {"seed": seed, "same_value": same, "false_blocks": len(false_blocks), "different_value": different,
            "released_errors": len(released), "context_accepted": [h for v, h in context if _value_in(v, h)],
            "context_total": len(context), "examples": {"false_blocks": false_blocks[:4], "released": released[:4]}}


if __name__ == "__main__":
    result = run()
    print(json.dumps(result, ensure_ascii=False, indent=1))
    sys.exit(1 if result["released_errors"] else 0)
