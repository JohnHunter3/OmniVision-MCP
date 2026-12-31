"""Desafio Emo Trap (T1 / 2.4): briefing original, duas versões comparáveis e ficha A/B, sem estúdio.

Os critérios técnicos são os de `music_studio.CRITERIA`, fixados antes da medição. Nada aqui avalia música:
a ficha fica em branco para uma pessoa.

    PYTHONPATH=src python benchmarks/music_challenge.py [--out PASTA]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path

BRIEF = {"genre": "emo trap", "title": "desafio emo trap", "intention": "melancólico, íntimo, contido nas estrofes e mais aberto depois",
         "references": ["guitarra limpa dedilhada", "808 profundo", "sino distante", "muito espaço para voz"],
         "vocal_space": True, "voice_sections": ["Tema A"], "bars": 32, "seed": 2024, "locked_roles": ["808", "bateria"]}
# B muda arranjo, timbre e dinâmica; 808 e bateria ficam travados
EDITS = [{"op": "regenerate", "role": "melodia", "section": ["Tema B", "Tema C"], "seed": 7},
         {"op": "timbre", "role": "harmonia", "timbre": "suave"},
         {"op": "velocity", "role": "harmonia", "section": "Tema A", "factor": 0.7},
         {"op": "mute", "role": "pad", "section": "Pausa"}]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", help="pasta nova para o pacote (padrão: temporária)")
    args = ap.parse_args()
    out = Path(args.out).expanduser().resolve() if args.out else Path(tempfile.mkdtemp(prefix="omni-emotrap-")) / "pacote"
    if out.exists():
        ap.error(f"a pasta já existe: {out}")
    with tempfile.TemporaryDirectory(prefix="omni-musica-") as work:
        root = Path(work).resolve()
        for var, name in (("XDG_CACHE_HOME", "cache"), ("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config"), ("OMNIVISION_STUDIO_DIR", "studio")):
            os.environ[var] = str(root / name)
        os.environ["OMNIVISION_ALLOWED_DIRS"] = str(root)
        from omnivision import music_studio
        from omnivision.core import reset_config
        reset_config()
        a = music_studio.music_version(BRIEF)
        b = music_studio.music_version(parent=a["plan"], edits=EDITS)
        repeat = music_studio.music_version(BRIEF)
        sheet = music_studio.music_listening_sheet(a["plan"], b["plan"])
        out.mkdir(parents=True)
        for label, version in (("versao_base", a), ("versao_derivada", b)):
            shutil.copytree(Path(version["plan"]).parent, out / label)
        shutil.copytree(sheet["folder"], out / "escuta")
        # o gabarito vale dentro do pacote, não na área temporária
        key = json.loads((out / "escuta/gabarito.json").read_text(encoding="utf-8"))
        for entry in key.values():
            entry["plan"] = "../versao_base/plan.json" if entry["id"] == a["id"] else "../versao_derivada/plan.json"
        (out / "escuta/gabarito.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
        checks = {label: json.loads((out / label / "plan.json").read_text(encoding="utf-8"))["checks"] for label in ("versao_base", "versao_derivada")}
        report = {"checks": checks, "level_match": sheet["level_match"], "same_seed_same_plan": repeat["id"] == a["id"],
                  "changed_in_derived": b["changed"], "seconds": a["seconds"], "bpm": a["bpm"], "key": a["key"],
                  "human_listening": "pendente", "not_evaluated": music_studio.NOT_EVALUATED, "package": str(out)}
        (out / "relatorio_tecnico.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    passed = report["same_seed_same_plan"] and report["level_match"]["ok"] and all(v["ok"] is not False for c in checks.values() for v in c.values())
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
