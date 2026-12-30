"""Exemplo de extensão: lê request.json, grava a saída em output_dir e responde em response.json.

É uma estimativa (largura média de 0,55 em por caractere), não uma medição da fonte.
"""

import json
import sys
import textwrap
from pathlib import Path

request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
p = request["inputs"]
width, height, font = max(1, p["width"]), max(1, p["height"]), max(1, p["font_px"])
per_line = max(1, int(width * 0.9 / (font * 0.55)))
lines = textwrap.wrap(p["title"], per_line) or [""]
alerts = []
if font < height / 40:
    alerts.append("fonte pequena para a altura do quadro")
if len(lines) > 2:
    alerts.append("título ocupa mais de duas linhas")
(Path(request["output_dir"]) / "report.json").write_text(
    json.dumps({"lines": lines, "alerts": alerts}, ensure_ascii=False), encoding="utf-8")
Path(request["response"]).write_text(
    json.dumps({"alerts": alerts, "lines": len(lines), "report": "report.json"}, ensure_ascii=False), encoding="utf-8")
