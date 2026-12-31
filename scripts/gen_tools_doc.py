"""Atualiza a lista de operações de docs/MCP_TOOLS.md a partir do registro. Uso: .venv/bin/python scripts/gen_tools_doc.py"""

import inspect
from pathlib import Path

from omnivision.ops import FLAT, REGISTRY

DOC = Path(__file__).resolve().parents[1] / "docs/MCP_TOOLS.md"
MARK = "<!-- operações: gerado por scripts/gen_tools_doc.py -->"
lines = [MARK, "", f"{len(FLAT)} operações em {len(REGISTRY)} grupos."]
for group, ops in REGISTRY.items():
    lines += ["", f"### {group}", ""]
    for name, fn in ops.items():
        params = ", ".join(p.name + ("" if p.default is p.empty else "?") for p in inspect.signature(fn).parameters.values()
                           if p.kind not in (p.VAR_KEYWORD, p.VAR_POSITIONAL))
        doc = " ".join((inspect.getdoc(fn) or "").split("\n\n")[0].split())
        lines.append(f"- `{name}({params})`" + (f": {doc}" if doc else ""))
head = DOC.read_text(encoding="utf-8").split(MARK)[0].rstrip()
DOC.write_text(head + "\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
print(len(FLAT), "operações")
