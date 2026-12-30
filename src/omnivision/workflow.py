"""Operações sobre projetos: editar, renderizar, exportar e o fluxo completo do pedido à entrega."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from . import captions, director, jobs, projects, quality, sound, styles
from .core import OmniError, report, safe_path, write_atomic
from .kdenlive import to_kdenlive
from .media import get_metadata
from .timeline import layout, summary, to_blender, to_edl, to_mlt, to_otio, validate

# funções que recebem uma timeline e devolvem {"timeline": ...}
EDITS = {"apply_style": styles.apply_style, "auto_reframe": director.auto_reframe, "synchronize_music": director.synchronize_music,
         "plan_sound_design": sound.plan_sound_design, "apply_corrections": quality.apply_corrections}
EXPORTS = {"otio": (".otio", to_otio), "edl": (".edl", to_edl), "mlt": (".mlt", to_mlt), "kdenlive": (".kdenlive", to_kdenlive),
           "blender": (".blend", to_blender)}


def edit_project(project: str, operation: str, params: dict | None = None) -> dict:
    """Aplica uma edição à timeline atual do projeto e salva como nova versão.
    operation: apply_style, auto_reframe, synchronize_music, plan_sound_design, apply_corrections ou set
    (params = campos da timeline a trocar, ex.: {"look": {"preset": "cinema"}})."""
    tl, params = projects.load_timeline(project), dict(params or {})
    if operation == "set":
        r: dict = {"timeline": validate(tl | params)}
    elif operation in EDITS:
        if operation == "apply_style":
            params.setdefault("project", project)
            params.setdefault("domain", projects.manifest(project).get("domain", ""))
        try:
            r = EDITS[operation](tl, **params)
        except TypeError as exc:
            raise OmniError(f"Parâmetros inválidos para {operation}: {exc}") from exc
    else:
        raise OmniError(f"Edição desconhecida: {operation}. Opções: set, {', '.join(EDITS)}")
    v = projects.save_timeline(project, r["timeline"], operation)
    return {"project": project, "version": v["version"], "summary": summary(r["timeline"]), **{k: x for k, x in r.items() if k not in ("timeline", "summary")}}


def start_edit(project: str, brief: dict | None = None, style: str | dict | None = None, music: str = "", options: dict | None = None) -> dict:
    """Primeira montagem do projeto a partir das fontes registradas (salva a versão 1 em diante)."""
    m, d = projects.manifest(project), projects.folder(project)
    kinds = {s["path"]: get_metadata(s["path"])["type"] for s in m["sources"]}
    visual = [p for p, k in kinds.items() if k in ("video", "image")]
    music = music or next((p for p, k in kinds.items() if k == "audio"), "")
    if brief is None and (d / "brief.json").is_file():
        brief = projects._read(d / "brief.json")
    elif brief and not (d / "brief.json").is_file():  # as variações e revisões seguintes usam o mesmo pedido
        projects.write_atomic(d / "brief.json", json.dumps(brief, ensure_ascii=False, indent=1))
    r = director.generate_timeline(visual, brief, styles._resolve(style) if style else None, music, project, m.get("domain", ""), options)
    v = projects.save_timeline(project, r["timeline"], "montagem inicial")
    projects.write_report(project, "decisoes.json", {k: r[k] for k in ("summary", "decisions", "preferences_used")})
    return {"project": project, "version": v["version"], "summary": r["summary"], "decisions": r["decisions"], "preferences_used": r["preferences_used"]}


def _render(project: str, version: int, quality_: str, sub: str, mode: str) -> dict:
    from .render import render
    v = version or projects.manifest(project)["timeline_version"]
    tl = projects.load_timeline(project, v)
    out = projects.out_file(project, sub, f"{projects.slug(project)}_v{v:03d}.mp4")
    r = render(tl, out, quality_, mode)
    projects.log_event(project, "render " + quality_, version=v, file=out.name, encoder=r["encoder"])
    return r | {"project": project, "version": v}


def render_preview(project: str, version: int = 0, mode: str = "") -> dict:
    """Prévia reduzida em previews/. Trechos inalterados vêm do cache."""
    return _render(project, version, "preview", "previews", mode)


def render_final(project: str, version: int = 0, mode: str = "") -> dict:
    """Entrega em resolução total em exports/ (nunca sobrescreve uma anterior)."""
    return _render(project, version, "final", "exports", mode)


def _package(tl: dict, folder: Path, name: str) -> Path:
    """Projeto Kdenlive/MLT com a mídia copiada para media/ e caminhos relativos: a pasta pode mudar de lugar."""
    media = folder / "media"
    media.mkdir(parents=True, exist_ok=True)
    out = folder / f"{name}.kdenlive"
    to_kdenlive(tl, out)
    xml, copied = out.read_text(encoding="utf-8"), {}
    sources = [c["src"] for track in ("video", "audio", "overlays") for c in tl.get(track) or [] if c.get("src")]
    for src in dict.fromkeys(s for s in sources if not s.startswith("color:")):
        target = media / f"{len(copied) + 1:02d}_{projects.slug(Path(src).stem)}{Path(src).suffix.lower()}"
        shutil.copy2(safe_path(src), target)
        copied[src] = f"media/{target.name}"
    for src, relative in copied.items():  # o texto no XML está escapado; inclui o "velocidade:" do timewarp
        xml = xml.replace(f">{escape(src)}<", f">{relative}<").replace(f":{escape(src)}<", f":{relative}<")
    write_atomic(out, xml)
    return out


def export_project(project: str, formats: list[str], version: int = 0) -> dict:
    """Projeto editável em editable/: otio, edl, mlt, kdenlive, blender, davinci (pasta com mídia convertida e script);
    pacote (Kdenlive com a mídia junto e caminhos relativos); legendas: srt, vtt, ass, json, svg."""
    v = version or projects.manifest(project)["timeline_version"]
    tl, files = projects.load_timeline(project, v), {}
    if bad := [f for f in formats if f not in EXPORTS and f not in captions.FORMATS and f not in ("davinci", "pacote")]:
        raise OmniError(f"Formatos desconhecidos: {', '.join(bad)}. Opções: {', '.join([*EXPORTS, 'davinci', 'pacote', *captions.FORMATS])}")
    for f in formats:
        if f == "davinci":
            from .davinci import export
            files[f] = export(tl, projects.out_file(project, "editable", f"{projects.slug(project)}_v{v:03d}_davinci"), f"{projects.slug(project)}_v{v:03d}")
            continue
        if f == "pacote":
            folder = projects.out_file(project, "editable", f"{projects.slug(project)}_v{v:03d}_pacote")
            files[f] = str(_package(tl, folder, f"{projects.slug(project)}_v{v:03d}"))
            continue
        if f in EXPORTS:
            ext, fn = EXPORTS[f]
            out = projects.out_file(project, "editable", f"{projects.slug(project)}_v{v:03d}{ext}")
            fn(tl, out)
        else:
            if not tl["captions"]["words"]:
                raise OmniError("A timeline não tem legendas para exportar.")
            out = projects.out_file(project, "editable", f"{projects.slug(project)}_v{v:03d}.{f}")
            write_atomic(out, captions.render(tl["captions"]["words"], f, tl["width"], tl["height"], tl["captions"]["style"]))
        files[f] = str(out)
    projects.log_event(project, "exportado", version=v, formats=formats)
    return {"project": project, "version": v, "files": files,
            "note": "Transições e textos são traduzidos para o que cada programa suporta; legendas estilizadas e mixagem fina ficam no render."
                    + (" Para renderizar com melt ou kdenlive numa máquina sem tela: DISPLAY=:0 QT_QPA_PLATFORM=offscreen; sem isso a "
                       "imagem sai errada sem aviso." if {"kdenlive", "pacote"} & set(formats) else "")}


def correct_captions(project: str, corrections: dict[str, str]) -> dict:
    """Troca palavras das legendas do projeto ({"errado": "certo"}) sem mudar o tempo."""
    tl = projects.load_timeline(project)
    before = [w["w"] for w in tl["captions"]["words"]]
    tl["captions"]["words"] = captions.apply_corrections(tl["captions"]["words"], corrections)
    n = sum(a != w["w"] for a, w in zip(before, tl["captions"]["words"]))
    v = projects.save_timeline(project, tl, f"{n} palavras corrigidas")
    return {"project": project, "version": v["version"], "changed": n}


def get_edit(project: str, version: int = 0) -> dict:
    """Timeline do projeto em formato compacto, com o tempo de cada clipe."""
    tl = projects.load_timeline(project, version)
    clips = [{"id": c["id"], "at": round(p["start"] / tl["fps"], 2), "file": Path(c["src"]).name, "in": c["in"], "out": c["out"],
              **{k: c[k] for k in ("transition", "zoom", "speed") if c.get(k) not in (None, 1.0)}} for c, p in zip(tl["video"], layout(tl))]
    text = " ".join(w["w"] for w in tl["captions"]["words"])
    return {"summary": summary(tl), "clips": clips[:80], "titles": tl["titles"], "audio": [
        {"id": a["id"], "file": Path(a["src"]).name, "role": a["role"], "at": a["at"], "gain_db": a["gain_db"]} for a in tl["audio"]],
        "look": tl["look"], "caption_text": text[:1200], "caption_style": tl["captions"]["style"]}


def produce(request: str, sources: list[str], name: str = "", domain: str = "", music: str = "", reference: str = "", style: str = "",
            brief: dict | None = None, formats: list[str] | None = None, sfx: str = "", wait: bool = False) -> dict:
    """Fluxo completo em segundo plano: briefing → montagem → efeitos → ciclo de qualidade → render final →
    revisão → projeto editável. Devolve workflow_id; acompanhe com get_job. sfx: low|medium|high."""
    if reference and style:
        raise OmniError("Use reference (arquivo) ou style (salvo), não os dois.")
    if sfx and sfx not in ("low", "medium", "high"):
        raise OmniError("sfx deve ser low, medium ou high.")
    files = [str(safe_path(s)) for s in [*sources, *([music] if music else [])]]
    b = director.create_brief(request, domain=domain, **(brief or {}))["brief"]
    pid = (projects.create_project if name else projects.create_numbered)(name or b["title"], domain, files, b)["project"]
    steps: list[dict] = []
    edit: dict[str, Any] = {"project": pid, "music": music}
    if reference:
        steps.append({"id": "referencia", "operation": "extract_style", "params": {"path": str(safe_path(reference))}})
        edit["style"] = "$referencia"
    elif style:
        edit["style"] = styles.get_style(style)
    steps.append({"id": "montagem", "operation": "start_edit", "params": edit})
    last = "montagem"
    if sfx:
        steps.append({"id": "efeitos", "operation": "edit_project", "after": [last],
                      "params": {"project": pid, "operation": "plan_sound_design", "params": {"density": sfx}}})
        last = "efeitos"
    steps += [{"id": "qualidade", "operation": "run_quality_cycle", "params": {"project": pid}, "after": [last]},
              {"id": "final", "operation": "render_final", "params": {"project": pid}, "after": ["qualidade"]},
              {"id": "revisao", "operation": "review_project", "params": {"project": pid, "path": "$final.path"}},
              {"id": "editavel", "operation": "export_project", "params": {"project": pid, "formats": formats or ["otio", "kdenlive"]}, "after": ["qualidade"]}]
    wf = jobs.submit_workflow(steps, name=pid)
    out = {"project": pid, "brief": b, **wf}
    return out | {"status": jobs.wait(wf["workflow_id"], 600)} if wait else out


def review_project(project: str, path: str = "", version: int = 0) -> dict:
    """Revisão técnica da última entrega do projeto contra a timeline; salva o relatório."""
    d = projects.folder(project)
    if not path:
        files = sorted([*(d / "exports").glob("*.mp4")] or [*(d / "previews").glob("*.mp4")], key=lambda f: f.stat().st_mtime)
        if not files:
            raise OmniError("O projeto ainda não tem render.")
        path = str(files[-1])
    r = quality.review_render(path, projects.load_timeline(project, version))
    r["suggestions"] = [{k: c[k] for k in ("code", "action", "automatic")} for c in quality.suggest_corrections(r)]
    r["report"] = projects.write_report(project, "revisao.json", r)
    report(1.0, "revisado")
    return r
