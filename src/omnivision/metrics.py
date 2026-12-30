"""Métricas de desempenho importadas de arquivos locais, ligadas à versão exata de cada peça.

Só agregados (nunca nomes, telefones ou mensagens), só de arquivo CSV/JSON: nada é conectado a anúncios, redes ou CRM.
Ausente é "indisponível", nunca zero. A comparação é observacional: descreve associação, não causa.
"""

from __future__ import annotations

import csv
import json
import math
import re
import time
from datetime import date
from pathlib import Path

from . import memory, projects
from .core import OmniError, config, digest, file_lock, safe_output, safe_path, write_atomic

COUNTS = ("impressions", "reach", "plays", "completions", "clicks", "conversations", "meetings_scheduled",
          "meetings_held", "sales")
KEY = ("piece", "version", "platform", "traffic", "period_start", "period_end", "timezone", "attribution_days")
FIELDS = ("origin", *KEY, *COUNTS, "spend", "currency")
RATES = {"completion_rate": ("completions", "plays"), "click_rate": ("clicks", "impressions"),
         "scheduled_rate": ("meetings_scheduled", "conversations"), "meeting_rate": ("meetings_held", "conversations"),
         "sales_rate": ("sales", "conversations")}
WITHIN = (("reach", "impressions"), ("completions", "plays"), ("clicks", "impressions"),
          ("meetings_scheduled", "conversations"), ("meetings_held", "meetings_scheduled"),
          ("meetings_held", "conversations"))
Z = 1.959964  # 95%
MAX_RECORDS, MAX_BYTES = 5000, 4 * 1024**2
CAUTION = ("Associação observada, não causa: público, horário, verba e distribuição não foram sorteados. "
           "O intervalo supõe eventos independentes; conversas e reproduções não são pessoas únicas.")


def _file(dataset: str) -> Path:
    if not re.fullmatch(r"[\w-]{1,60}", dataset or ""):
        raise OmniError("dataset: use de 1 a 60 letras, números, '_' ou '-'.")
    return safe_output(config().studio_dir / "metrics" / f"{dataset}.json")


def _load(path: Path) -> dict:
    if not path.is_file():
        return {"definitions": {}, "records": [], "history": [], "plans": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, store: dict) -> None:
    write_atomic(path, json.dumps(store, ensure_ascii=False, indent=1))


def _text(value, where: str) -> str:
    s = str(value if value is not None else "").strip()
    # nada é avaliado; recusar o que uma planilha trataria como fórmula evita que isso saia num relatório reaberto nela
    if not s or len(s) > 200 or s[0] in "=+-@" or "\0" in s:
        raise OmniError(f"{where}: texto obrigatório de até 200 caracteres, sem começar com = + - @.")
    return s


def _number(value, where: str, integer: bool):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    pattern = r"\d{1,12}" if integer else r"\d{1,12}(\.\d{1,4})?"
    if isinstance(value, bool) or not re.fullmatch(pattern, str(value).strip()):
        raise OmniError(f"{where}: esperado número {'inteiro ' if integer else ''}não negativo (ponto decimal), "
                        f"recebido {str(value)[:40]!r}.")
    return int(str(value).strip()) if integer else float(value)


def _record(row, where: str) -> dict:
    if not isinstance(row, dict):
        raise OmniError(f"{where}: cada registro deve ser um objeto.")
    unknown = sorted(str(k) for k in row if k not in FIELDS)
    if unknown:
        raise OmniError(f"{where}: colunas não aceitas ({', '.join(unknown)[:200]}). Só agregados: {', '.join(FIELDS)}.")
    out = {k: _text(row.get(k), f"{where}.{k}") for k in ("origin", *KEY[:-1])}
    if out["origin"] not in ("ficticio", "autorizado"):
        raise OmniError(f"{where}.origin: use 'ficticio' ou 'autorizado'.")
    if out["traffic"] not in ("organic", "paid"):
        raise OmniError(f"{where}.traffic: use 'organic' ou 'paid'.")
    try:
        if date.fromisoformat(out["period_end"]) < date.fromisoformat(out["period_start"]):
            raise OmniError(f"{where}: period_end é anterior a period_start.")
    except ValueError as exc:
        raise OmniError(f"{where}: período em AAAA-MM-DD.") from exc
    out["attribution_days"] = _number(row.get("attribution_days"), f"{where}.attribution_days", True)
    if out["attribution_days"] is None:
        raise OmniError(f"{where}.attribution_days é obrigatório.")
    for k in COUNTS:
        out[k] = _number(row.get(k), f"{where}.{k}", True)
    out["spend"] = _number(row.get("spend"), f"{where}.spend", False)
    out["currency"] = None
    if out["spend"] is not None:
        out["currency"] = str(row.get("currency") or "").strip()
        if not re.fullmatch(r"[A-Z]{3}", out["currency"]):
            raise OmniError(f"{where}.currency: informe a moeda do gasto (ex.: BRL).")
    for part, whole in WITHIN:
        if out[part] is not None and out[whole] is not None and out[part] > out[whole]:
            raise OmniError(f"{where}: total incoerente, {part} ({out[part]}) maior que {whole} ({out[whole]}).")
    return out


def _read(source: Path) -> tuple[list, dict]:
    if source.stat().st_size > MAX_BYTES:
        raise OmniError("Arquivo de métricas acima de 4 MB.")
    try:
        content = source.read_text(encoding="utf-8-sig")
        if source.suffix.lower() == ".json":
            data = json.loads(content)
            return data["records"], dict(data.get("definitions") or {})
        rows = list(csv.DictReader(content.splitlines()))
    except (ValueError, KeyError, TypeError, csv.Error) as exc:
        raise OmniError('Arquivo ilegível: CSV com cabeçalho ou JSON {"definitions": {}, "records": []}.') from exc
    if any(None in r for r in rows):
        raise OmniError("CSV com linhas de colunas a mais que o cabeçalho.")
    return rows, {}


def import_metrics(path: str, dataset: str, definitions: dict | None = None, campaign: str = "", revise: bool = False) -> dict:
    """Importa CSV/JSON de métricas. Repetir o mesmo arquivo não soma nada; mudar um registro exige revise=True.

    definitions = {indicador: definição e unidade} (obrigatória para cada indicador presente; no JSON pode vir no
    arquivo). campaign: exige que (piece, version) seja uma versão construída dessa campanha (version = fingerprint).
    """
    source = safe_path(path, {".csv", ".json"})
    rows, found = _read(source)
    if not isinstance(rows, list) or not 0 < len(rows) <= MAX_RECORDS:
        raise OmniError(f"O arquivo deve ter de 1 a {MAX_RECORDS} registros.")
    records = [_record(r, f"registro {i + 1}") for i, r in enumerate(rows)]
    defined = {k: _text(v, f"definitions.{k}") for k, v in (found | (definitions or {})).items()}
    used = {k for r in records for k in (*COUNTS, "spend") if r[k] is not None}
    if missing := sorted(used - set(defined)):
        raise OmniError(f"Falta a definição de: {', '.join(missing)} (parâmetro definitions).")
    if campaign:
        folder = projects.folder(campaign)
        for r in records:
            piece, version = r["piece"], r["version"]
            if not (re.fullmatch(r"[\w-]+", piece) and re.fullmatch(r"[0-9a-f]+", version)
                    and (folder / "pieces" / piece / version / "done.json").is_file()):
                raise OmniError(f"A campanha {campaign} não tem a versão {piece}@{version} construída.")
    target = _file(dataset)
    with file_lock(target.with_suffix(".lock")):
        store = _load(target)
        clash = sorted(k for k, v in defined.items() if store["definitions"].get(k, v) != v)
        if clash:
            raise OmniError(f"Definição diferente da já importada: {', '.join(clash)}. Use outro dataset; "
                            "indicadores incompatíveis não se misturam.")
        stored = {tuple(r[k] for k in KEY): r for r in store["records"]}
        added = same = revised = 0
        for r in records:
            key = tuple(r[k] for k in KEY)
            old = stored.get(key)
            if old == r:
                same += 1
                continue
            if old:
                if not revise:
                    raise OmniError(f"Registro {r['piece']}@{r['version']} {r['period_start']} já importado com outros "
                                    "valores; use revise=True para substituir (a versão anterior fica no histórico).")
                store["history"].append(old | {"replaced_at": time.strftime("%Y-%m-%d %H:%M:%S")})
                revised += 1
            else:
                for other in stored.values():
                    if (all(other[k] == r[k] for k in ("piece", "version", "platform", "traffic"))
                            and other["period_start"] <= r["period_end"] and r["period_start"] <= other["period_end"]):
                        raise OmniError(f"Período sobreposto para {r['piece']}@{r['version']}: somar contaria duas vezes.")
                added += 1
            stored[key] = r
        store["definitions"] |= defined
        store["records"] = list(stored.values())
        _save(target, store)
    return {"dataset": dataset, "added": added, "unchanged": same, "revised": revised, "records": len(store["records"]),
            "versions": sorted({f"{r['piece']}@{r['version']}" for r in store["records"]})}


# ------------------------------------------------------------------------------ teste e comparação
def plan_test(dataset: str, test: str, metric: str, variable: str, variants: dict, min_sample: int = 100,
              horizon_days: int = 7, min_difference: float = 0.02) -> dict:
    """Fixa, antes dos dados, métrica principal, variável alterada, amostra mínima, horizonte e regra de decisão.

    variants = {"A": {"version": "peça@versão", "value": "o que muda"}, "B": {...}}. Um teste não pode ser reescrito;
    se já havia dados das versões, ele fica exploratório e não gera sugestão.
    """
    if metric not in RATES:
        raise OmniError(f"metric deve ser um de: {', '.join(RATES)}")
    test, variable = _text(test, "test"), _text(variable, "variable")
    if not re.fullmatch(r"[\w-]{1,60}", variable):
        raise OmniError("variable: uma só palavra (ex.: abertura).")
    if not isinstance(variants, dict) or set(variants) != {"A", "B"} or any(
            not isinstance(v, dict) or set(v) != {"version", "value"} or "@" not in str(v.get("version"))
            for v in variants.values()):
        raise OmniError('variants deve ser {"A": {"version": "peça@versão", "value": "..."}, "B": {...}}.')
    arms = {k: {f: _text(v[f], f"variants.{k}.{f}") for f in ("version", "value")} for k, v in variants.items()}
    if any(arms["A"][f] == arms["B"][f] for f in ("version", "value")):
        raise OmniError("A e B precisam de versões e valores diferentes.")
    for name, value, low in (("min_sample", min_sample, 1), ("horizon_days", horizon_days, 1)):
        if not isinstance(value, int) or isinstance(value, bool) or value < low:
            raise OmniError(f"{name} deve ser um inteiro >= {low}.")
    if not isinstance(min_difference, (int, float)) or not 0 <= min_difference < 1:
        raise OmniError("min_difference é uma fração de 0 a 1 (0.02 = 2 pontos percentuais).")
    target = _file(dataset)
    with file_lock(target.with_suffix(".lock")):
        store = _load(target)
        if test in store["plans"]:
            raise OmniError(f"O teste '{test}' já foi fixado; crie outro nome.")
        have = {f"{r['piece']}@{r['version']}" for r in store["records"]}
        plan = {"metric": metric, "variable": variable, "variants": arms, "min_sample": min_sample,
                "horizon_days": horizon_days, "min_difference": float(min_difference),
                "before_data": not have & {v["version"] for v in arms.values()},
                "created": time.strftime("%Y-%m-%d %H:%M:%S")}
        store["plans"][test] = plan
        _save(target, store)
    return {"dataset": dataset, "test": test} | plan


def wilson(k: int, n: int) -> tuple[float, float]:
    p, z2 = k / n, Z * Z
    middle = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = Z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return middle - half, middle + half


def _arm(records: list[dict], metric: str) -> dict:
    top, bottom = RATES[metric]
    out = {"records": len(records), "numerator": None, "denominator": None, "rate": None, "ci95": None,
           "cost_per_meeting": None, "days": 0}
    if not records:
        return out
    out["days"] = sum((date.fromisoformat(r["period_end"]) - date.fromisoformat(r["period_start"])).days + 1
                      for r in {(r["period_start"], r["period_end"]): r for r in records}.values())
    if all(r[top] is not None and r[bottom] is not None for r in records):
        k, n = sum(r[top] for r in records), sum(r[bottom] for r in records)
        out |= {"numerator": k, "denominator": n}
        if n and k <= n:
            out |= {"rate": round(k / n, 6), "ci95": [round(v, 6) for v in wilson(k, n)]}
    currencies = {r["currency"] for r in records}
    if len(currencies) == 1 and None not in currencies and all(r["meetings_held"] is not None for r in records):
        meetings = sum(r["meetings_held"] for r in records)
        if meetings:
            out["cost_per_meeting"] = {"value": round(sum(r["spend"] for r in records) / meetings, 2),
                                       "currency": currencies.pop()}
    return out


def _compare(store: dict, test: str) -> dict:
    plan = store["plans"].get(test)
    if not plan:
        raise OmniError(f"Teste '{test}' não existe: fixe os critérios com plan_test.")
    records = {k: [r for r in store["records"] if f"{r['piece']}@{r['version']}" == v["version"]]
               for k, v in plan["variants"].items()}
    arms = {k: plan["variants"][k] | _arm(records[k], plan["metric"]) for k in ("A", "B")}
    reasons = []
    for k, arm in arms.items():
        if arm["rate"] is None:
            reasons.append(f"{k}: métrica indisponível (sem dados, dado ausente ou denominador zero)")
            continue
        if arm["denominator"] < plan["min_sample"]:
            reasons.append(f"{k}: amostra {arm['denominator']} abaixo do mínimo {plan['min_sample']}")
        if arm["days"] < plan["horizon_days"]:
            reasons.append(f"{k}: {arm['days']} dias, horizonte {plan['horizon_days']}")
    for field, label in (("platform", "plataforma"), ("traffic", "tráfego pago/orgânico"),
                         ("attribution_days", "janela de atribuição"), ("timezone", "fuso"), ("origin", "origem")):
        a, b = ({r[field] for r in records[k]} for k in ("A", "B"))
        if a and b and (a != b or len(a) > 1):
            reasons.append(f"condições diferentes ou misturadas: {label}")
    difference = None
    a, b = arms["A"], arms["B"]
    if a["rate"] is not None and b["rate"] is not None:
        d = b["rate"] - a["rate"]  # intervalo de Newcombe a partir dos de Wilson
        low = d - math.hypot(b["rate"] - b["ci95"][0], a["ci95"][1] - a["rate"])
        high = d + math.hypot(b["ci95"][1] - b["rate"], a["rate"] - a["ci95"][0])
        difference = {"b_minus_a": round(d, 6), "ci95": [round(low, 6), round(high, 6)]}
        if low <= 0 <= high:
            reasons.append("o intervalo da diferença inclui zero")
        if abs(d) < plan["min_difference"]:
            reasons.append(f"diferença menor que a mínima de {plan['min_difference']}")
    out = {"test": test, "metric": plan["metric"], "definitions": {m: store["definitions"].get(m) for m in RATES[plan["metric"]]},
           "criteria": {k: plan[k] for k in ("variable", "min_sample", "horizon_days", "min_difference", "before_data")},
           "arms": arms, "difference": difference, "verdict": "inconclusivo" if reasons else "diferença observada",
           "reasons": reasons, "caution": CAUTION, "suggestion": None}
    if not reasons and plan["before_data"]:
        winner = "B" if difference["b_minus_a"] > 0 else "A"
        out["suggestion"] = {"id": digest([test, plan, records]), "key": f"experiment.{plan['variable']}",
                             "value": plan["variants"][winner]["value"], "status": "aguarda confirmação",
                             "next": "repetir o teste; confirm_suggestion(confirm=True) só se a pessoa aprovar"}
    return out


def compare_metrics(dataset: str, test: str) -> dict:
    """Aplica os critérios fixados: taxas com numerador, denominador e IC 95%; inconclusivo se faltar base."""
    return _compare(_load(_file(dataset)), test)


def confirm_suggestion(dataset: str, test: str, suggestion_id: str, confirm: bool = False, project: str = "",
                       domain: str = "") -> dict:
    """Só com confirmação explícita a sugestão vira preferência, e só num projeto ou domínio (nunca global)."""
    if confirm is not True:
        raise OmniError("Nada foi gravado: confirme com confirm=True após a pessoa aprovar.")
    if not project and not domain:
        raise OmniError("Informe project ou domain: um teste não vira preferência global.")
    suggestion = compare_metrics(dataset, test)["suggestion"]
    if not suggestion or suggestion["id"] != suggestion_id:
        raise OmniError("Sugestão inexistente ou desatualizada (os dados mudaram): compare de novo.")
    evidence = f"métricas {dataset}/{test} ({suggestion_id}): associação observada, não causal"
    return memory.learn_preference(suggestion["key"], suggestion["value"], project, domain, evidence, explicit=True)
