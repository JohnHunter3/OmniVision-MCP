"""Laboratório de qualidade (PLANO-MESTRE 3.1): roda os benchmarks existentes numa base comparável e compara duas execuções.

    python benchmarks/lab.py run --out base.json                  # bateria curta
    python benchmarks/lab.py run --tier module --out novo.json    # intermediária; full = integração
    python benchmarks/lab.py run --only tracking_dev --out x.json
    python benchmarks/lab.py compare base.json novo.json          # sai com 1 se houver regressão

Os benchmarks não são alterados: cada um roda em processo próprio, com estúdio, XDG e TMPDIR temporários
(apagados no fim). Modelos já instalados são reaproveitados por link. Em máquina compartilhada, rode sob flock.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = 1
TIERS = ("quick", "module", "full")
# id: (nível, script, argumentos); "{out}" vira o arquivo JSON que o benchmark grava
CASES = {
    "tracking_dev": ("quick", "perception_tracking.py", ["--set", "dev"]),
    "tracking_holdout": ("quick", "perception_tracking.py", ["--set", "holdout"]),  # variação reservada
    "library_search": ("quick", "library_search.py", []),
    "temporal_search": ("quick", "perception_search.py", ["--out", "{out}"]),
    "video_events": ("module", "perception_video.py", ["--out", "{out}"]),
    "video_events_holdout": ("module", "perception_video.py", ["--holdout", "--out", "{out}"]),
    "music_perception": ("module", "perception_music.py", ["--json", "{out}"]),
    "speech": ("module", "perception_speech.py", ["--out", "{out}"]),
    "music": ("module", "music_challenge.py", []),
    "product_cases": ("module", "product_cases.py", []),
    "highlights": ("full", "highlights.py", []),
    "campaign": ("full", "campaign_challenge.py", []),
    "motion_3d": ("full", "motion_challenge.py", []),
    "distributed": ("full", "distributed_sim.py", []),
    "analysis_performance": ("full", "benchmark.py", ["--out", "{out}"]),
}
# palavras do nome da métrica que dizem em que direção ela piora; o que não casa só aparece como "mudou"
COST = re.compile(r"(^|[._])(seconds|wall_s|cpu_seconds|s_per_\w+|seconds_per_\w+|peak_(ram_)?mb|\w*ram_mb|vram\w*|cache_mb|size_mb)($|[._])|_m?s$")
LOWER = re.compile(r"wer|cer$|error|drift|false|invented|hallucin|clipping|miss|switch|lost|residual|fail|spurious|unsupported|unanswered|(^|[._])(mix|frag)$")
HIGHER = re.compile(r"accura|recall|precision|(^|[._])f1($|[._])|top_?[13]|hits?($|[._])|passed|correct|(^|[._])ok($|[._])|found|matched|score|mota|idf1")
LIMIT = 0.15                       # piora de tempo/memória que pede repetição
NOISE = {"mb": 20.0, "ms": 50.0, "s": 0.5}     # diferença absoluta abaixo disso é ruído de medição


def flatten(value, prefix: str = "") -> dict:
    """Folhas numéricas e booleanas de um JSON como {caminho.pontilhado: valor}."""
    if isinstance(value, (bool, int, float)):
        return {prefix: value}
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):  # linhas identificadas pelo próprio nome, quando houver, para a ordem não importar
        items = ((next((str(x[k]) for k in ("id", "name", "case", "question", "query") if isinstance(x, dict) and k in x), i), x)
                 for i, x in enumerate(value))
    else:
        return {}
    out: dict = {}
    for k, v in items:
        out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    return out


def parse_output(stdout: str, out_file: Path) -> dict:
    """Métricas de um benchmark: arquivo --out, último JSON impresso, ou as linhas [ok]/[FALHA]."""
    if out_file.is_file():
        return flatten(json.loads(out_file.read_text(encoding="utf-8")))
    decoder, at, found = json.JSONDecoder(), 0, {}
    while (m := re.compile(r"^\s*\{", re.M).search(stdout, at)):
        try:
            value, at = decoder.raw_decode(stdout, m.end() - 1)
            found.update(flatten(value))
        except ValueError:
            at = m.end()
    case = ""
    for line in stdout.splitlines():
        if m := re.match(r"caso (\d+) - .*: (PASSOU|FALHOU)", line):
            case = f"caso{m[1]}"
            found[f"{case}.passed"] = m[2] == "PASSOU"
        elif case and (m := re.match(r"\s+\[(ok|FALHA)\] ([^:]+)", line)):
            found[f"{case}.{m[2].strip()}.ok"] = m[1] == "ok"
    return found


def _text(*command: str) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=30, check=True, encoding="utf-8").stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""  # não inventa o que não deu para medir


def _digest(files) -> str:
    h = hashlib.sha256()
    for f in sorted(files):
        h.update(str(f.relative_to(ROOT)).encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def environment(models: Path) -> dict:
    info = Path("/proc/cpuinfo")
    cpu = re.search(r"model name\s*:\s*(.+)", info.read_text(encoding="utf-8")) if info.is_file() else None
    version = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "src/omnivision/__init__.py").read_text(encoding="utf-8"))
    ffmpeg = _text("ffmpeg", "-version").splitlines()
    return {
        "version": version[1] if version else "",
        "sha": _text("git", "-C", str(ROOT), "rev-parse", "HEAD"),
        "dirty": bool(_text("git", "-C", str(ROOT), "status", "--porcelain", "--", "src", "benchmarks")),
        "source_sha256": _digest([*(ROOT / "src").rglob("*.py"), *(ROOT / "benchmarks").glob("*.py")]),
        "hardware": {"cpu": cpu[1] if cpu else "", "threads": os.cpu_count(), "ram_gb": round(psutil.virtual_memory().total / 2**30),
                     "gpu": _text("nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader")},
        "software": {"python": platform.python_version(), "kernel": platform.release(), "ffmpeg": ffmpeg[0] if ffmpeg else ""},
        "models": {str(f.relative_to(models)): f.stat().st_size for f in sorted(models.rglob("*")) if f.is_file()} if models.is_dir() else {},
        "config": {k: v for k, v in sorted(os.environ.items()) if k.startswith("OMNIVISION_") and not k.endswith(("_DIR", "_DIRS"))},
        "load_average": round(os.getloadavg()[0], 2),
    }


def run_case(script: Path, args: list[str], work: Path, models: Path, timeout: int) -> dict:
    """Roda um benchmark isolado e mede tempo, CPU e pico de RAM do maior processo."""
    work.mkdir(parents=True)
    out = work / "out.json"
    (work / "data/omnivision").mkdir(parents=True)
    (work / "tmp").mkdir()
    if models.is_dir():
        (work / "data/omnivision/models").symlink_to(models)
    env = os.environ | {"PYTHONPATH": str(ROOT / "src"), "TMPDIR": str(work / "tmp"), "XDG_DATA_HOME": str(work / "data"),
                        "XDG_CACHE_HOME": str(work / "cache"), "XDG_CONFIG_HOME": str(work / "config"),
                        "OMNIVISION_STUDIO_DIR": str(work / "studio"), "OMNIVISION_ALLOWED_DIRS": str(work)}
    command = [sys.executable, str(script), *[a.replace("{out}", str(out)) for a in args]]
    began = time.monotonic()
    with (work / "stdout").open("w", encoding="utf-8") as so, (work / "stderr").open("w", encoding="utf-8") as se:
        proc = subprocess.Popen(command, cwd=ROOT, env=env, stdout=so, stderr=se, start_new_session=True)
        while True:
            pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
            if pid:
                break
            if time.monotonic() - began > timeout:
                os.killpg(proc.pid, 9)  # só o grupo que este laboratório criou
                _, status, usage = os.wait4(proc.pid, 0)
                break
            time.sleep(0.05)
        proc.returncode = os.waitstatus_to_exitcode(status)
    stdout, stderr = (work / "stdout").read_text(errors="replace", encoding="utf-8"), (work / "stderr").read_text(errors="replace", encoding="utf-8")
    result = {"exit": proc.returncode, "seconds": round(time.monotonic() - began, 2),
              "cpu_seconds": round(usage.ru_utime + usage.ru_stime, 2), "peak_ram_mb": round(usage.ru_maxrss / 1024),
              "metrics": {}, "output_sha256": hashlib.sha256(stdout.encode()).hexdigest()}
    try:
        result["metrics"] = parse_output(stdout, out)
    except ValueError as exc:
        result["error"] = f"saída ilegível: {exc}"
    if proc.returncode:
        result["error"] = stderr.strip()[-600:] or f"saiu com {proc.returncode}"
    return result


def run(tier: str = "quick", only: list[str] | None = None, cases: dict | None = None, timeout: int = 3600) -> dict:
    cases = CASES if cases is None else cases
    if unknown := set(only or []) - set(cases):
        raise SystemExit(f"caso desconhecido: {', '.join(sorted(unknown))}. Opções: {', '.join(cases)}")
    chosen = [n for n, c in cases.items() if (n in only if only else TIERS.index(c[0]) <= TIERS.index(tier))]
    models = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "omnivision/models"
    report = {"schema": SCHEMA, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "tier": "only" if only else tier,
              **environment(models), "cache": "frio", "human_evaluation": "avaliação humana pendente", "cases": {}}
    work = Path(tempfile.mkdtemp(prefix="omni-lab-"))
    try:
        for name in chosen:
            _, script, args = cases[name]
            result = run_case(ROOT / "benchmarks" / script, args, work / name, models, timeout)
            report["cases"][name] = result | {"args": [script, *args]}
            print(f"{name}: {'ok' if not result['exit'] else 'FALHA'} {result['seconds']} s, {result['peak_ram_mb']} MB, "
                  f"{len(result['metrics'])} métricas", file=sys.stderr, flush=True)
            shutil.rmtree(work / name, ignore_errors=True)  # um caso de cada vez no tmpfs
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return report


def judge(name: str, before, after) -> str:
    """'regressao', 'melhora' ou 'mudou' para uma métrica que difere entre as duas execuções."""
    key = name.lower()
    if COST.search(key) and not LOWER.search(key):  # erro em segundos é qualidade, sem folga
        floor = NOISE["mb" if "mb" in key else "ms" if key.endswith("_ms") else "s"]
        if abs(after - before) <= floor or abs(after - before) <= LIMIT * abs(before):
            return ""
        return "regressao" if after > before else "melhora"
    worse_when_up = True if LOWER.search(key) else False if HIGHER.search(key) else None
    if isinstance(before, bool) and isinstance(after, bool):
        worse_when_up = bool(worse_when_up)  # booleano sem pista no nome é uma verificação: perder o "sim" é regressão
    if worse_when_up is None:
        return "mudou"
    return "regressao" if (after > before) == worse_when_up else "melhora"


def compare(base: dict, new: dict) -> dict:
    """Compara por identificador de caso. Condições diferentes viram aviso; custo entre elas não é julgado como igual."""
    warnings = [f"{k} difere entre as execuções" for k in ("hardware", "models", "software", "config", "tier", "cache")
                if base.get(k) != new.get(k)]
    out = {"base": {k: base.get(k) for k in ("version", "sha", "dirty", "at")},
           "new": {k: new.get(k) for k in ("version", "sha", "dirty", "at")},
           "warnings": warnings, "regressions": [], "improvements": [], "changes": []}
    for name, a in base["cases"].items():
        b = new["cases"].get(name)
        if b is None:
            out["regressions"].append({"case": name, "metric": "caso", "base": "executado", "new": "ausente"})
            continue
        if a["args"] != b["args"]:
            warnings.append(f"{name}: argumentos diferentes")
        if not a["exit"] and b["exit"]:
            out["regressions"].append({"case": name, "metric": "exit", "base": 0, "new": b["exit"], "error": b.get("error", "")[-200:]})
        left = {**a["metrics"], **{f"lab.{k}": a[k] for k in ("seconds", "peak_ram_mb")}}
        right = {**b["metrics"], **{f"lab.{k}": b[k] for k in ("seconds", "peak_ram_mb")}}
        for metric, before in left.items():
            row = {"case": name, "metric": metric, "base": before, "new": right.get(metric, "ausente")}
            if metric not in right:
                out["regressions"].append(row)  # métrica que sumiu não pode passar calada
            elif right[metric] != before and (verdict := judge(metric, before, right[metric])):
                out[{"regressao": "regressions", "melhora": "improvements", "mudou": "changes"}[verdict]].append(row)
    out["not_in_base"] = sorted(set(new["cases"]) - set(base["cases"]))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run")
    r.add_argument("--tier", choices=TIERS, default="quick")
    r.add_argument("--only", nargs="+")
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--timeout", type=int, default=3600, help="segundos por caso")
    c = sub.add_parser("compare")
    c.add_argument("base", type=Path)
    c.add_argument("new", type=Path)
    args = ap.parse_args(argv)
    if args.command == "run":
        report = run(args.tier, args.only, timeout=args.timeout)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return 1 if any(c["exit"] or c.get("error") for c in report["cases"].values()) else 0
    result = compare(*(json.loads(p.read_text(encoding="utf-8")) for p in (args.base, args.new)))
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 1 if result["regressions"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
