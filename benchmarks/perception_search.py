#!/usr/bin/env python3
"""Temporal evidence: annotated questions over synthetic event lists, answered by analyze.search.

    python benchmarks/perception_search.py [--out results.json]

Synthetic events measure retrieval only, not OCR or transcription accuracy.
"""

from __future__ import annotations

import argparse
import inspect
import json
from pathlib import Path

from omnivision import analyze


def _e(t, end, kind, text):
    return {"t": float(t), "end": float(end), "type": kind, "text": text}


# a loan offer: the screen and the narrator disagree on the instalment
AD = [
    _e(0, 8, "cena", "cena 1 (movimento baixo)"),
    _e(1, 4, "texto", "Simule totalmente grátis"),
    _e(2, 7, "fala", "olha só essa condição para trocar de carro"),
    _e(9, 14, "texto", "Entrada R$ 4.000"),
    _e(18, 24, "texto", "Parcela R$ 337,30"),
    _e(19, 23, "fala", "a parcela sai por 340 reais por mês"),
    _e(25, 29, "legenda", "Sujeito a análise de crédito"),
    _e(40, 44, "texto", "Total R$ 1.337,30"),
    _e(41, 45, "fala", "no total são 1337 reais e 30 centavos"),
    _e(60, 64, "texto", "Parcela R$ 289,90"),
    _e(61, 63, "fala", "ou em doze vezes de 289 reais e 90 centavos"),
]
# a screen recording of a settings page
APP = [
    _e(2, 30, "texto", "Salvar alterações"),
    _e(3, 6, "texto", "Aviso: versão de teste"),
    _e(4, 9, "fala", "primeiro preencha o nome do projeto"),
    _e(12, 15, "fala", "agora clique em salvar"),
    _e(16, 20, "texto", "Aviso: as alterações substituem o arquivo anterior"),
    _e(22, 26, "fala", "pronto, o arquivo foi gravado"),
    _e(31, 33, "texto", "Erro de conexão"),
    _e(50, 52, "texto", "Ferramentas"),
]
# the same word on screen all the way through
LONG = [_e(i * 3, i * 3 + 2, "texto", f"Oferta {i}: parcela R$ {100 + i},00") for i in range(120)]

LISTS = {"ad": AD, "app": APP, "long": LONG}

# id, list, query, expected interval (None: the honest answer is absence), values the reply must carry, extra args
QUESTIONS = [
    ("kw-value", "ad", "337,30", (18, 24), ["337,30"], {}),
    ("kw-words", "ad", "parcela 289,90", (60, 64), ["289,90"], {}),
    ("kw-spoken", "ad", "1337,30", (40, 45), ["1337,30"], {}),
    ("kw-word", "ad", "total", (40, 45), ["1337,30"], {}),
    ("kw-caption", "ad", "crédito", (25, 29), [], {}),
    ("nl-both", "ad", "em que momento a tela mostra a parcela e qual valor é falado nesse trecho", (18, 24),
     ["337,30", "340"], {}),
    ("nl-price", "ad", "o preço de R$ 289,90 aparece?", (60, 64), ["289,90"], {}),
    ("nl-entry", "ad", "quando aparece a entrada na tela?", (9, 14), ["4000"], {}),
    ("nl-credit", "ad", "onde falam sobre a análise de crédito?", (25, 29), [], {}),
    ("nl-after", "app", "aviso que aparece depois de clicar em salvar", (16, 20), [], {}),
    ("nl-before", "app", "o aviso que aparece antes de clicar em salvar", (3, 6), [], {}),
    ("nl-error", "app", "em que momento aparece o erro de conexão?", (31, 33), [], {}),
    ("range", "ad", "parcela", (60, 64), ["289,90"], {"start_time": 50}),
    ("neg-price", "ad", "esse preço de R$ 199,90 aparece?", None, [], {}),
    ("neg-near", "ad", "37,30", None, [], {}),
    ("neg-bigger", "ad", "aparece a parcela de R$ 1.337,30?", None, [], {}),
    ("neg-word", "ad", "quando aparece a parcela do seguro?", None, [], {}),
    ("neg-warn", "app", "aviso de senha que aparece depois de clicar em salvar", None, [], {}),
    ("neg-anchor", "app", "aviso que aparece depois de clicar em excluir", None, [], {}),
    ("neg-sub", "app", "em que momento aparece o ferro?", None, [], {}),
]


def _ask(events, query, **kw):
    analyze.load = lambda _: {"analysis_id": "bench", "events": events}
    known = inspect.signature(analyze.search).parameters  # older search has no time range
    return analyze.search("bench", query, **{k: v for k, v in kw.items() if k in known})


def _overlaps(hit, interval):
    return hit["t"] <= interval[1] and hit["end"] >= interval[0]


def run() -> dict:
    original, rows = analyze.load, []
    try:
        for qid, name, query, expected, values, extra in QUESTIONS:
            r = _ask(LISTS[name], query, **extra)
            top = r["hits"][:3]
            said = [analyze._values_form(analyze._fold(x["text"])) for h in top for x in [h, *h.get("nearby", [])]]
            rows.append({"id": qid, "answerable": expected is not None, "total": r["total"],
                         "top1": bool(expected and top and _overlaps(top[0], expected)),
                         "top3": bool(expected and any(_overlaps(h, expected) for h in top)),
                         "values": all(any(analyze._has(v, s) for s in said) for v in values) if values else None,
                         "error_s": abs(top[0]["t"] - expected[0]) if expected and top else None,
                         "bytes": len(json.dumps(r, ensure_ascii=False).encode())})
        common = {f"limit_{n}": len(json.dumps(_ask(LONG, "parcela", limit=n), ensure_ascii=False).encode())
                  for n in (30, 3)}
    finally:
        analyze.load = original
    pos = [r for r in rows if r["answerable"]]
    neg = [r for r in rows if not r["answerable"]]
    errors = [r["error_s"] for r in pos if r["error_s"] is not None]
    valued = [r for r in pos if r["values"] is not None]
    return {"summary": {
        "top1": f"{sum(r['top1'] for r in pos)}/{len(pos)}",
        "top3": f"{sum(r['top3'] for r in pos)}/{len(pos)}",
        "values_in_top3": f"{sum(r['values'] for r in valued)}/{len(valued)}",
        "unanswered": sum(not r["total"] for r in pos),
        "mean_error_s": round(sum(errors) / len(errors), 2) if errors else None,
        "claims_without_evidence": f"{sum(r['total'] > 0 for r in neg)}/{len(neg)}",
        "mean_bytes": round(sum(r["bytes"] for r in rows) / len(rows)),
        "bytes_common_word": common}, "questions": rows}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    report = run()
    for row in report["questions"]:
        print(row)
    print(json.dumps(report["summary"], ensure_ascii=False, indent=1))
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
