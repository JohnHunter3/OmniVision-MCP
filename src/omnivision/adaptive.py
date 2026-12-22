"""Inteligência adaptativa: registra execuções e recomenda estratégias com base no que já funcionou.

Mecanismo: estatística sobre execuções passadas (média suavizada). Não treina modelos nem altera código.
"""

from __future__ import annotations

import statistics
import time
from typing import Any

from .core import OmniError
from .perf import Meter
from .store import db, dumps


def record(operation: str, strategy: str, context: Any, seconds: float, peak_mb: float, ok: bool,
           error: str = "", score: float | None = None) -> int:
    with db() as con:
        cur = con.execute("INSERT INTO runs(operation,strategy,context,seconds,peak_mb,ok,error,score,at)"
                          " VALUES(?,?,?,?,?,?,?,?,?)",
                          (operation, strategy, dumps(context)[:2000], round(seconds, 3), round(peak_mb, 1),
                           int(ok), error[:500], score, time.time()))
        con.execute("DELETE FROM runs WHERE id <= (SELECT MAX(id) FROM runs) - 5000")
        return cur.lastrowid


def score_target(target: str, score: float) -> int:
    """Liga a opinião do usuário às execuções que produziram o alvo (projeto ou arquivo)."""
    if len(target.strip()) < 3:
        return 0
    with db() as con:
        return con.execute("UPDATE runs SET score=? WHERE instr(context, ?) > 0 AND id IN "
                           "(SELECT id FROM runs WHERE instr(context, ?) > 0 ORDER BY id DESC LIMIT 5)",
                           (score, target, target)).rowcount


def recommend(operation: str) -> dict:
    """Compara estratégias já usadas numa operação: sucesso, nota, tempo e memória."""
    with db() as con:
        rows = con.execute("SELECT * FROM runs WHERE operation=? ORDER BY id DESC LIMIT 500",
                           (operation,)).fetchall()
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["strategy"] or "padrão", []).append(r)
    ranked = []
    for name, rs in groups.items():
        scores = [r["score"] for r in rs if r["score"] is not None]
        ok = sum(r["ok"] for r in rs)
        # médias suavizadas: poucas amostras não vencem por sorte
        success = (ok + 1) / (len(rs) + 2)
        quality = (sum(scores) + 0.5 * 2) / (len(scores) + 2)
        good = [r["seconds"] for r in rs if r["ok"]]
        ranked.append({"strategy": name, "runs": len(rs), "success_rate": round(ok / len(rs), 2),
                       "score_avg": round(statistics.mean(scores), 2) if scores else None,
                       "seconds_median": round(statistics.median(good), 2) if good else None,
                       "peak_mb_max": max((r["peak_mb"] or 0 for r in rs), default=0),
                       "index": round(success * 0.5 + quality * 0.5, 3)})
    ranked.sort(key=lambda x: (-x["index"], x["seconds_median"] or 1e9))
    enough = bool(ranked) and ranked[0]["runs"] >= 3
    return {"operation": operation, "recommended": ranked[0]["strategy"] if enough else None,
            "strategies": ranked, "note": None if enough else "Evidência insuficiente (mínimo de 3 execuções)."}


def regressions(factor: float = 1.6, minimum: int = 6) -> dict:
    """Operações cujas 3 execuções mais recentes ficaram bem mais lentas ou passaram a falhar."""
    with db() as con:
        rows = con.execute("SELECT operation, strategy, seconds, ok FROM runs ORDER BY id").fetchall()
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault((r["operation"], r["strategy"]), []).append(r)
    found = []
    for (op, st), rs in groups.items():
        if len(rs) < minimum:
            continue
        old, new = rs[:-3], rs[-3:]
        a = [r["seconds"] for r in old if r["ok"]]
        b = [r["seconds"] for r in new if r["ok"]]
        fail_old, fail_new = 1 - sum(r["ok"] for r in old) / len(old), 1 - sum(r["ok"] for r in new) / 3
        if a and b and statistics.median(b) > statistics.median(a) * factor + 0.5:
            found.append({"operation": op, "strategy": st, "type": "lentidão",
                          "before_s": round(statistics.median(a), 2), "now_s": round(statistics.median(b), 2)})
        if fail_new > fail_old + 0.34:
            found.append({"operation": op, "strategy": st, "type": "falhas",
                          "before": round(fail_old, 2), "now": round(fail_new, 2)})
    return {"regressions": found, "note": "Tempos variam com o tamanho da mídia; confirme antes de concluir."}


def experiment(operation: str, strategies: dict[str, dict], base_params: dict | None = None,
               metric: str = "", higher_is_better: bool = True) -> dict:
    """Roda a mesma operação com 2-4 conjuntos de parâmetros sobre o mesmo material e compara.
    metric: caminho no resultado (ex.: 'score' ou 'loudness.integrated_lufs'); vazio = tempo."""
    from . import ops
    if not 2 <= len(strategies) <= 4:
        raise OmniError("Informe de 2 a 4 estratégias: {nome: {parâmetros}}.")
    if operation == "experiment":
        raise OmniError("Um experimento não pode conter outro.")
    results = []
    for name, params in strategies.items():
        with Meter() as m:
            try:
                out, error = ops.run(operation, {**(base_params or {}), **params}, strategy=name), ""
            except OmniError as exc:
                out, error = None, str(exc)
        value: Any = m.seconds
        if metric:
            value = out
            for part in metric.split("."):
                value = value.get(part) if isinstance(value, dict) else None
        results.append({"strategy": name, "ok": not error, "error": error or None, "metric": value, **m.report()})
    valid = [r for r in results if r["ok"] and isinstance(r["metric"], (int, float))]
    better = max if metric and higher_is_better else min
    winner = better(valid, key=lambda r: r["metric"])["strategy"] if valid else None
    if len(valid) > 1 and len({r["metric"] for r in valid}) == 1:
        winner = None
    return {"operation": operation, "metric": metric or "seconds", "results": results, "winner": winner,
            "note": "Uma execução por estratégia; a primeira pode pagar o custo de cache frio. Nada foi "
                    "aplicado automaticamente."}


def history(operation: str = "", limit: int = 20) -> list[dict]:
    with db() as con:
        rows = con.execute("SELECT * FROM runs" + (" WHERE operation=?" if operation else "")
                           + " ORDER BY id DESC LIMIT ?", ((operation,) if operation else ()) + (limit,))
        return [dict(r) for r in rows]
