"""Adaptadores de Remotion (animações em React) e Natron (composição por nós), executados localmente.

Remotion: composições próprias em `bridges/remotion/`, renderizadas com o Remotion já instalado em
`config().remotion_dir` (somente leitura) e um Chrome/Chromium já presente; nada é baixado.
Natron: `bridges/natron_comp.py` roda dentro do NatronRenderer e monta o grafo real. O vídeo final é
sempre codificado pelo ffmpeg a partir da sequência PNG do Natron (o WriteFFmpeg embutido desloca as cores).
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import tempfile
import time
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from . import captions, host, projects
from .capabilities import program
from .core import (IMAGE_EXT, VIDEO_EXT, OmniError, config, digest, ffmpeg_input, file_lock, heavy_slot, report, run,
                   safe_output, safe_path, tool)

BRIDGES = Path(__file__).parent / "bridges"
_HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")


# ------------------------------------------------------------------------------- comuns
def _number(name: str, v, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise OmniError(f"'{name}' deve ser um número entre {lo:g} e {hi:g}.")
    return v


def _free(path: Path) -> Path:
    p, i = path, 2
    while p.exists():
        p, i = path.with_name(f"{path.stem}_{i}{path.suffix}"), i + 1
    return p


def _target(project: str, sub: str, name: str, kind: str) -> Path:
    if project:
        return safe_output(projects.out_file(project, sub, name))
    return safe_output(_free(config().exports_dir / kind / name))


def _publish(tmp: Path, final: Path) -> Path:
    """Move para o destino sem jamais sobrescrever (outro processo pode ter ocupado o nome)."""
    while True:
        target = _free(final)
        try:
            out = target.open("xb")
        except FileExistsError:
            continue
        try:
            with out, tmp.open("rb") as src:
                shutil.copyfileobj(src, out)
        except BaseException:
            target.unlink(missing_ok=True)  # o arquivo é nosso: acabou de ser criado
            raise
        return target


def _scratch(kind: str) -> Path:
    d = config().cache_dir / kind / "tmp"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return Path(tempfile.mkdtemp(dir=d))


def _probe(path: Path, count: bool = False) -> dict:
    cmd = [tool("ffprobe"), "-v", "error", "-protocol_whitelist", "file,pipe,crypto,data", "-show_streams",
           "-show_format", "-of", "json", *(["-count_frames"] if count else []), str(path)]
    data = json.loads(run(cmd, timeout=600).stdout)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not video:
        raise OmniError(f"Sem imagem/vídeo legível em {path.name}.")
    fps = float(Fraction(video["r_frame_rate"])) if video.get("r_frame_rate", "0/0") != "0/0" else 0.0
    frames = int(video.get("nb_read_frames") or video.get("nb_frames") or 0)
    duration = float(video.get("duration") or data.get("format", {}).get("duration") or 0)
    rotation = any(abs(s.get("rotation", 0)) % 180 == 90 for s in video.get("side_data_list", []))
    return {"width": video["width"], "height": video["height"], "fps": fps, "frames": frames or round(duration * fps),
            "duration": duration, "pix_fmt": video.get("pix_fmt", ""), "tags": video.get("tags", {}),
            "rotated": rotation, "tags_color": video.get("color_space") not in (None, "unknown"),
            "audio": any(s.get("codec_type") == "audio" for s in data["streams"])}


# ------------------------------------------------------------------------------ Remotion
# tipo: str | color | num | words; default None = obrigatório
_COMMON = {"accent": ("color", "#FFD23F"), "background": ("color", "#0B1020")}
TEMPLATES = {
    "captions_pop": ("Legendas palavra a palavra com destaque sincronizado.", _COMMON | {
        "words": ("words", None), "color": ("color", "#FFFFFF"), "position": ("num", 0.62, 0.1, 0.9),
        "density": ("str", "low", 12), "uppercase": ("bool", True)}),
    "title_card": ("Abertura com título e subtítulo animados em camadas.", _COMMON | {
        "title": ("str", None, 120), "subtitle": ("str", "", 200), "kicker": ("str", "", 40),
        "accent": ("color", "#FF5C8A")}),
    "stat_counter": ("Número animado com rótulo e barra de progresso (formato pt-BR).", _COMMON | {
        "value": ("num", None, -1e12, 1e12), "label": ("str", None, 80), "from": ("num", 0, -1e12, 1e12),
        "max": ("num", 0, 0, 1e12), "decimals": ("num", 0, 0, 4), "prefix": ("str", "", 8),
        "suffix": ("str", "", 8), "caption": ("str", "", 160), "accent": ("color", "#35E0A1")}),
}


def list_remotion_templates() -> list[dict]:
    return [{"template": name, "description": text,
             "props": {k: {"type": v[0], "required": v[1] is None, "default": v[1]} for k, v in spec.items()}}
            for name, (text, spec) in TEMPLATES.items()]


def _words(value) -> list[dict]:
    if not isinstance(value, list) or not 0 < len(value) <= 5000:
        raise OmniError("'words' deve ser uma lista (1 a 5000) de {w, start, end}.")
    out, last = [], 0.0
    for i, item in enumerate(value):
        text = (item.get("w") or item.get("word")) if isinstance(item, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 60:
            raise OmniError(f"words[{i}]: 'w' deve ser um texto de até 60 caracteres.")
        start = _number(f"words[{i}].start", item.get("start"), 0, 86400)
        end = _number(f"words[{i}].end", item.get("end"), 0, 86400)
        if end <= start or start < last:
            raise OmniError(f"words[{i}]: exige end > start e palavras em ordem de tempo.")
        last = start
        out.append({"w": text.strip(), "start": start, "end": end})
    return out


def _props(template: str, props: dict) -> dict:
    if template not in TEMPLATES:
        raise OmniError(f"Modelo desconhecido: {template}. Use: {', '.join(TEMPLATES)}.")
    spec = TEMPLATES[template][1]
    if not isinstance(props, dict):
        raise OmniError("'props' deve ser um objeto.")
    if extra := set(props) - set(spec):
        raise OmniError(f"Props desconhecidas em {template}: {', '.join(sorted(map(str, extra)))}. Use: {', '.join(spec)}.")
    out = {}
    for key, (kind, default, *limits) in spec.items():
        value = props.get(key, default)
        if value is None:
            raise OmniError(f"Prop obrigatória ausente em {template}: '{key}'.")
        if kind == "words":
            value = _words(value)
        elif kind == "color" and not (isinstance(value, str) and _HEX.match(value)):
            raise OmniError(f"'{key}' deve ser uma cor no formato #RRGGBB.")
        elif kind == "bool" and not isinstance(value, bool):
            raise OmniError(f"'{key}' deve ser true ou false.")
        elif kind == "num":
            value = _number(key, value, *limits)
        elif kind == "str" and (not isinstance(value, str) or len(value) > limits[0]
                                or (default is None and not value.strip())):
            raise OmniError(f"'{key}' deve ser um texto {'não vazio ' if default is None else ''}de até {limits[0]} caracteres.")
        out[key] = value
    if template == "captions_pop" and out["density"] not in captions.DENSITY:
        raise OmniError(f"'density' deve ser um de: {', '.join(captions.DENSITY)}.")
    return out


def _browser() -> tuple[str, str]:
    """(executável, chrome-mode) de um navegador já instalado."""
    local = config().remotion_dir / "node_modules/.remotion"
    shell = next((str(p) for p in local.glob("**/chrome-headless-shell") if p.is_file()), None)
    if shell := shell or shutil.which("chrome-headless-shell"):
        return shell, "headless-shell"
    if Path("/usr/lib/chromium/chromium").is_file():  # evita o script que injeta flags do usuário
        return "/usr/lib/chromium/chromium", "chrome-for-testing"
    for name in ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome"):
        if found := shutil.which(name):
            return found, "chrome-for-testing"
    raise OmniError("Nenhum navegador para o Remotion (chrome-headless-shell, Chromium ou Google Chrome). "
                    "Instale o Chromium pelo gerenciador de pacotes; o OmniVision não baixa nada sozinho.")


def remotion_available() -> bool:
    modules = config().remotion_dir / "node_modules"
    if not (shutil.which("node") and (modules / "@remotion/cli/remotion-cli.js").is_file()):
        return False
    try:
        _browser()
    except OmniError:
        return False
    return True


def _remotion_root() -> Path:
    """Projeto de trabalho próprio: cópia das composições + links para os pacotes (o cache do bundle fica aqui)."""
    source = BRIDGES / "remotion"
    files = {p.name: p.read_text(encoding="utf-8") for p in sorted(source.glob("*.ts*"))}
    modules = config().remotion_dir / "node_modules"
    base = config().cache_dir / "remotion"
    base.mkdir(parents=True, exist_ok=True)
    root = base / digest([files, str(modules)])
    with file_lock(base / "setup.lock"):
        if not (root / "ready").is_file():
            (root / "src").mkdir(parents=True, exist_ok=True)
            (root / "node_modules").mkdir(exist_ok=True)
            for name, text in files.items():
                (root / "src" / name).write_text(text, encoding="utf-8")
            (root / "package.json").write_text('{"private": true}', encoding="utf-8")
            for entry in modules.iterdir():
                link = root / "node_modules" / entry.name
                if entry.name not in (".cache", ".remotion") and not link.exists():
                    host.link(link, entry)
            (root / "ready").touch()
    return root


def render_remotion(template: str, props: dict, duration: float = 4, size: tuple[int, int] = (1080, 1920), fps: int = 30,
                    project: str = "", transparent: bool = False, still: float | None = None, fmt: str = "") -> dict:
    """Renderiza um modelo próprio. `still` (segundos) gera um PNG desse instante.

    Vídeo: MP4 H.264; com `transparent`, ProRes 4444 (.mov, padrão) ou WebM VP9 com alpha (fmt="webm"). Sem áudio.
    """
    clean = _props(template, props)
    if not isinstance(size, (list, tuple)) or len(size) != 2:
        raise OmniError("'size' deve ser (largura, altura).")
    width, height = (int(_number("size", v, 128, 3840)) for v in size)
    if width % 2 or height % 2:
        raise OmniError("Largura e altura devem ser pares.")
    if fps != int(_number("fps", fps, 1, 60)):
        raise OmniError("'fps' deve ser inteiro.")
    fps = int(fps)
    frames = round(_number("duration", duration, 0.1, 600) * fps)
    if frames < 1:
        raise OmniError("Duração menor que um quadro.")
    fmt = fmt or ("mov" if transparent else "mp4")
    if still is None and fmt not in (("mov", "webm") if transparent else ("mp4",)):
        raise OmniError("fmt inválido: use mp4 (opaco) ou mov/webm (transparent=True).")
    if still is not None:
        _number("still", still, 0, duration)
        fmt = "png"
    if not remotion_available():
        _browser()  # erro específico quando só falta o navegador
        raise OmniError(f"Remotion indisponível: preciso de node e de {config().remotion_dir}/node_modules.")

    warnings = []
    if template == "captions_pop":
        words = clean.pop("words")
        clean["blocks"] = captions.group(words, width / height, clean.pop("density"))
        if words[-1]["end"] > frames / fps:
            warnings.append(f"Há palavras além da duração ({frames / fps:g}s); elas não aparecem.")
    clean |= {"durationInFrames": frames, "fps": fps, "width": width, "height": height, "transparent": bool(transparent)}
    final = _target(project, "previews" if still is not None else "exports", f"{template}.{fmt}", "remotion")

    browser, mode = _browser()
    codec = {"mp4": ["--codec=h264", "--color-space=bt709", "--muted", "--crf=18"],
             "mov": ["--codec=prores", "--prores-profile=4444", "--image-format=png", "--pixel-format=yuva444p10le", "--muted"],
             "webm": ["--codec=vp9", "--image-format=png", "--pixel-format=yuva420p", "--muted"],
             "png": [f"--frame={min(round((still or 0) * fps), frames - 1)}", "--image-format=png"]}[fmt]
    started = time.monotonic()
    with heavy_slot():
        report(0.05, "preparando Remotion")
        root = _remotion_root()
        work = _scratch("remotion")
        try:
            (work / "props.json").write_text(json.dumps(clean, ensure_ascii=False), encoding="utf-8")
            out = work / f"out.{fmt}"
            cli = config().remotion_dir / "node_modules/@remotion/cli/remotion-cli.js"
            cmd = [tool("node"), str(cli), "still" if fmt == "png" else "render", str(root / "src/index.ts"),
                   template.replace("_", "-"), str(out), f"--props={work / 'props.json'}", *codec,
                   f"--browser-executable={browser}", f"--chrome-mode={mode}", "--log=error",
                   *([] if fmt == "png" else ["--concurrency=2"])]
            report(0.1, "renderizando")
            # core.run não tem cwd; `env --chdir` faz o CLI tratar o projeto de trabalho como raiz
            done = run([tool("env"), "--chdir", str(root), *cmd], timeout=config().timeout_s, check=False)
            if done.returncode or not out.is_file():
                tail = (done.stderr + b"\n" + done.stdout).decode(errors="replace").strip().splitlines()
                raise OmniError("Remotion falhou: " + " | ".join([t.strip() for t in tail if t.strip()][:6])[:900])
            info = _probe(out, count=True)
            if (info["width"], info["height"]) != (width, height):
                raise OmniError(f"Remotion gerou {info['width']}x{info['height']}, esperado {width}x{height}.")
            if fmt != "png":
                if info["frames"] != frames or abs(info["fps"] - fps) > 0.01:
                    raise OmniError(f"Remotion gerou {info['frames']} quadros a {info['fps']:g} fps, esperado {frames} a {fps}.")
                alpha = "yuva" in info["pix_fmt"] or info["tags"].get("alpha_mode", info["tags"].get("ALPHA_MODE")) == "1"
                if transparent and not alpha:
                    raise OmniError("A saída do Remotion não tem canal alpha.")
            final = _publish(out, final)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    if project:
        projects.log_event(project, "remotion", template=template, file=final.name)
    report(1.0, "pronto")
    return {"path": str(final), "template": template, "frames": 1 if fmt == "png" else frames, "width": width,
            "height": height, "fps": fps, "transparent": bool(transparent),
            "seconds": round(time.monotonic() - started, 2), "browser": browser, "warnings": warnings}


# -------------------------------------------------------------------------------- Natron
FLATPAK_ID = "fr.natron.Natron"
_OPS = {  # tipo: {parâmetro: (padrão, mínimo, máximo)}
    "chroma_key": {"acceptance": (120, 1, 180), "suppression": (40, 0, 180), "lift": (0, 0, 1), "gain": (1, 0, 10),
                   "clip_black": (0.15, 0, 0.9), "clip_white": (0.95, 0.05, 1)},
    "grade": {"gain": (1, 0, 20), "gamma": (1, 0.05, 20), "offset": (0, -1, 1)},
    "blur": {"size": (10, 0, 500)},
    "transform": {"x": (0, -16384, 16384), "y": (0, -16384, 16384), "scale": (1, 0.01, 50), "rotate": (0, -360, 360)},
}


def natron_available() -> bool:
    return bool(shutil.which("flatpak") and program("natron"))


def _operations(operations, has_fg: bool) -> list[dict]:
    if operations is not None and (not isinstance(operations, list) or len(operations) > 30):
        raise OmniError("'operations' deve ser uma lista com até 30 itens.")
    out = []
    for i, op in enumerate(operations or []):
        kind = op.get("type") if isinstance(op, dict) else None
        if kind not in _OPS:
            raise OmniError(f"operations[{i}].type deve ser um de: {', '.join(_OPS)}.")
        target = op.get("target", "foreground" if has_fg else "background")
        if target not in ("foreground", "background") or (target == "foreground" and not has_fg):
            raise OmniError(f"operations[{i}].target deve ser 'background' ou, havendo foreground, 'foreground'.")
        extra = {"color", "despill"} if kind == "chroma_key" else set()
        if unknown := set(op) - set(_OPS[kind]) - extra - {"type", "target"}:
            raise OmniError(f"operations[{i}]: parâmetros desconhecidos para {kind}: {', '.join(sorted(unknown))}.")
        clean = {"type": kind, "target": target}
        for key, (default, lo, hi) in _OPS[kind].items():
            value = op.get(key, default)
            if kind == "grade" and isinstance(value, (list, tuple)):
                if len(value) != 3:
                    raise OmniError(f"operations[{i}].{key} deve ser número ou [r, g, b].")
                clean[key] = [_number(f"operations[{i}].{key}", v, lo, hi) for v in value]
            else:
                value = _number(f"operations[{i}].{key}", value, lo, hi)
                clean[key] = [value] * 3 if kind == "grade" else value
        if kind == "chroma_key":
            color = op.get("color", "#00FF00")
            if not (isinstance(color, str) and _HEX.match(color)):
                raise OmniError(f"operations[{i}].color deve ser #RRGGBB.")
            rgb = [int(color[j:j + 2], 16) / 255 for j in (1, 3, 5)]
            clean["color"] = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]  # Natron trabalha em linear
            clean["despill"] = op.get("despill", True)
            if not isinstance(clean["despill"], bool):
                raise OmniError(f"operations[{i}].despill deve ser true ou false.")
            clean["screen"] = "blue" if rgb[2] > rgb[1] else "green"
            if clean["clip_black"] >= clean["clip_white"]:
                raise OmniError(f"operations[{i}]: clip_black deve ser menor que clip_white.")
        out.append(clean)
    return out


def _source(path: str, role: str) -> tuple[Path, dict]:
    p = safe_path(path, IMAGE_EXT | VIDEO_EXT)
    info = _probe(p)
    info["still"] = p.suffix.lower() in IMAGE_EXT and p.suffix.lower() != ".gif"
    if info["still"] and set("#%:") & set(str(p)):
        raise OmniError(f"O Natron interpreta '#', '%' e ':' em caminhos; renomeie o arquivo de {role}: {p.name}")
    if info["rotated"] and not info["still"]:  # o ffmpeg já gira ao extrair os quadros
        info["width"], info["height"] = info["height"], info["width"]
    if max(info["width"], info["height"]) > 4096:
        raise OmniError(f"{p.name}: o limite é 4096 px no lado maior.")
    return p, info


def _extract(source: Path, info: dict, target: Path, start: float, fps: float, first: int, frames: int) -> str:
    """Vídeo → sequência PNG (o ReadFFmpeg do Natron 2.5 derruba o processo em alguns tamanhos, ex.: 540x960)."""
    target.mkdir(parents=True)
    matrix = "" if info["tags_color"] else f":in_color_matrix={'bt709' if info['height'] >= 720 else 'bt601'}"
    run([tool("ffmpeg"), "-v", "error", "-nostdin", "-ss", f"{start:.6f}", *ffmpeg_input(source), "-map", "0:v:0",
         "-vf", f"fps={fps:g},scale=flags=accurate_rnd+full_chroma_int{matrix},format=rgb24", "-frames:v", str(frames),
         "-start_number", str(first), str(target / "frame_%06d.png")])
    if not any(target.iterdir()):
        raise OmniError(f"Nenhum quadro extraído de {source.name} a partir de {start:g}s.")
    return str(target / "frame_######.png")


def _run_natron(spec: dict, work: Path, readable: list[Path], writable: list[Path]) -> dict:
    """Executa natron_comp.py dentro do flatpak; o sucesso vem do JSON de resultado, não do código de saída."""
    script = work / "natron_comp.py"
    shutil.copyfile(BRIDGES / "natron_comp.py", script)
    spec_file, result = work / "spec.json", work / "result.json"
    result.unlink(missing_ok=True)
    spec_file.write_text(json.dumps(spec | {"result": str(result)}, ensure_ascii=False), encoding="utf-8")
    env = dict(os.environ)
    data_home = Path(env.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not (data_home / "flatpak/app" / FLATPAK_ID).is_dir():  # XDG isolado esconderia a instalação do usuário
        for var in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            env.pop(var, None)
    mounts = [f"--filesystem={d}:ro" for d in sorted({str(d) for d in readable})]
    mounts += [f"--filesystem={d}" for d in sorted({str(work), *map(str, writable)})]
    if any(":" in m.split("=", 1)[1].removesuffix(":ro") for m in mounts):
        raise OmniError("Pastas com ':' no nome não podem ser expostas ao Natron.")
    cmd = [tool("flatpak"), "run", "--die-with-parent", "--unshare=network", "--nosocket=x11", "--nosocket=pulseaudio", *mounts,
           f"--env=OV_SPEC={spec_file}", "--command=/app/natron/bin/NatronRenderer", FLATPAK_ID, "--no-settings", "-t", str(script)]
    done = run(cmd, timeout=config().timeout_s, check=False, env=env)
    log = (done.stdout + done.stderr).decode(errors="replace")
    errors = [ln.strip() for ln in log.splitlines() if re.search(r"error|persistent message|traceback|failed", ln, re.I)
              and "OpenGL" not in ln and "init.py" not in ln]
    if not result.is_file():
        raise OmniError("O Natron terminou sem resultado: " + " | ".join(errors[-5:])[:900])
    data = json.loads(result.read_text(encoding="utf-8"))
    if not data.get("ok"):
        raise OmniError(f"Natron: {data.get('error', 'falha desconhecida')} " + " | ".join(errors[-3:])[:600])
    return data


def compose_natron(background: str, foreground: str = "", operations: list[dict] | None = None, project: str = "",
                   start: float = 0, duration: float | None = None, fmt: str = "mp4") -> dict:
    """Compõe com nós reais do Natron (Read → ajustes → Merge → Write) e salva um .ntp editável.

    operations (em ordem; `target` = foreground|background):
    chroma_key{color,acceptance,suppression,lift,gain,clip_black,clip_white,despill},
    grade{gain,gamma,offset: número ou [r,g,b]}, blur{size px}, transform{x,y em px (y para baixo), scale, rotate graus
    anti-horários}. O foreground é ajustado (fit) ao quadro do background. fmt: mp4 | mov (ProRes) | png | exr
    (png/exr = pasta com a sequência; EXR é linear).

    chroma_key: informe em `color` o verde/azul real do material; clip_black/clip_white limpam o matte.

    Limitações: entradas em vídeo são convertidas pelo ffmpeg em sequências PNG (no fps do background), guardadas
    em `<projeto>_media/` ao lado do .ntp, pois o leitor de vídeo do Natron 2.5 corrompe a memória em alguns
    tamanhos; a saída é codificada pelo ffmpeg (o áudio vem do background). O Natron roda sem OpenGL (só CPU) e
    falha ao encerrar o interpretador, por isso o resultado é conferido por arquivo e não pelo código de saída.
    """
    if fmt not in ("mp4", "mov", "png", "exr"):
        raise OmniError("fmt deve ser mp4, mov, png ou exr.")
    ops = _operations(operations, bool(foreground))
    _number("start", start, 0, 86400)
    if duration is not None:
        _number("duration", duration, 0.01, 600)
    bg, binfo = _source(background, "background")
    fg, finfo = _source(foreground, "foreground") if foreground else (None, None)
    if not natron_available():
        raise OmniError(f"Natron não encontrado (flatpak {FLATPAK_ID}).")

    warnings = []
    video = next((i for i in (binfo, finfo) if i and not i["still"]), None)
    fps = round(video["fps"], 5) if video else 30.0
    if not 1 <= fps <= 120:
        raise OmniError(f"Taxa de quadros não suportada: {fps:g}.")
    first = 1 + round(start * fps)
    if not binfo["still"] and start >= binfo["duration"]:
        raise OmniError("'start' está além do fim do vídeo de fundo.")
    if duration is not None:
        frames = max(1, round(duration * fps))
    elif video:
        frames = max(1, round((video["duration"] - start) * fps))
    else:
        frames = 1 if fmt in ("png", "exr") else round(3 * fps)
    if frames > 18000:
        raise OmniError("Trecho longo demais para o Natron (máximo de 18000 quadros).")
    for info, role in ((binfo, "background"), (finfo, "foreground")):
        if info and not info["still"] and (start + (frames - 1) / fps) > info["duration"]:
            warnings.append(f"O {role} é mais curto que o trecho: o último quadro é repetido.")

    stem = f"natron-{projects.slug(bg.stem) if re.search('[A-Za-z0-9]', bg.stem) else 'comp'}"
    final = _target(project, "exports", stem if fmt in ("png", "exr") else f"{stem}.{fmt}", "natron")
    ntp = _target(project, "editable", f"{stem}.ntp", "natron")
    seq = "png" if fmt != "exr" else "exr"
    started = time.monotonic()
    media = _free(ntp.parent / f"{ntp.stem}_media")
    need = sum(i["width"] * i["height"] * 2 * frames for i in (binfo, finfo) if i and not i["still"])
    need += binfo["width"] * binfo["height"] * 2 * frames
    with heavy_slot():
        safe_output(ntp)
        if need > shutil.disk_usage(ntp.parent).free - config().min_free_disk_gb * 1024**3:
            raise OmniError(f"Espaço insuficiente: o trecho exige cerca de {need / 1e9:.1f} GB em quadros intermediários.")
        work = _scratch("natron")
        saved = False
        try:
            inputs = {}
            for role, source, info in (("background", bg, binfo), ("foreground", fg, finfo)):
                inputs[role] = "" if source is None else str(source) if info["still"] else _extract(
                    source, info, media / role, start, fps, first, frames)
            (work / "frames").mkdir()
            # o .ntp salvo aponta o Write para uma pasta própria ao lado dele, não para a temporária
            rerender = _free(ntp.parent / f"{ntp.stem}_render")
            spec = {"mode": "compose", **inputs, "operations": ops,
                    "width": binfo["width"], "height": binfo["height"], "fps": fps, "first": first,
                    "last": first + frames - 1, "output": str(work / "frames" / f"frame_######.{seq}"),
                    "project_file": str(work / ntp.name), "saved_output": str(rerender / f"frame_######.{seq}")}
            report(0.1, "compondo no Natron")
            readable = [p for p, i in ((bg, binfo), (fg, finfo)) if p and i["still"]] + ([media] if media.is_dir() else [])
            data = _run_natron(spec, work, readable, [])
            images = sorted((work / "frames").glob(f"frame_*.{seq}"))
            if len(images) != frames or not (work / ntp.name).is_file():
                raise OmniError(f"O Natron gerou {len(images)} de {frames} quadros.")
            report(0.7, "codificando")
            if fmt in ("png", "exr"):
                while True:
                    final = _free(final)
                    try:
                        final.mkdir()
                        break
                    except FileExistsError:
                        continue
                for image in images:
                    shutil.move(image, final / image.name)
            else:
                out = work / f"out.{fmt}"
                audio = [] if binfo["still"] or not binfo["audio"] else [
                    "-ss", f"{start:.6f}", "-t", f"{frames / fps:.6f}", *ffmpeg_input(bg)]
                video_codec = (["-c:v", "libx264", "-crf", "17", "-preset", "medium", "-pix_fmt", "yuv420p"] if fmt == "mp4"
                               else ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le"])
                run([tool("ffmpeg"), "-v", "error", "-nostdin", "-framerate", f"{fps:g}", "-start_number", str(first),
                     "-i", str(work / "frames" / "frame_%06d.png"), *audio, "-map", "0:v:0",
                     *(["-map", "1:a:0", "-c:a", "aac" if fmt == "mp4" else "pcm_s16le"] if audio else []),
                     "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2,scale=out_color_matrix=bt709:out_range=tv", *video_codec,
                     "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                     "-threads", str(config().threads), str(out)])
                got = _probe(out, count=True)["frames"]
                if got != frames:
                    raise OmniError(f"A codificação gerou {got} quadros, esperado {frames}.")
                final = _publish(out, final)
            ntp = _publish(work / ntp.name, ntp)
            rerender.mkdir(exist_ok=True)
            saved = True
        finally:
            shutil.rmtree(work, ignore_errors=True)
            if not saved:  # sem .ntp, os quadros extraídos não servem para nada
                shutil.rmtree(media, ignore_errors=True)
    if project:
        projects.log_event(project, "natron", file=final.name, editable=ntp.name)
    report(1.0, "pronto")
    return {"path": str(final), "project_file": str(ntp), "frames": frames, "fps": fps, "width": binfo["width"],
            "height": binfo["height"], "nodes": data["nodes"], "seconds": round(time.monotonic() - started, 2),
            "warnings": warnings}


def inspect_natron(path: str) -> dict:
    """Lista os nós de um .ntp lendo apenas o XML: nenhum script, expressão ou callback é executado."""
    p = safe_path(path, {".ntp"})
    if p.stat().st_size > 50 * 1024**2:
        raise OmniError("Projeto Natron grande demais para inspecionar (50 MB).")
    raw = p.read_bytes()
    if b"<!ENTITY" in raw:
        raise OmniError("Projeto com entidades XML: recusado.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise OmniError(f"Arquivo .ntp ilegível: {exc}") from exc
    nodes, scripts = [], []
    for item in root.iter("item"):
        name = item.findtext("Plugin_script_name")
        if not name:
            continue
        inputs = {e.findtext("first"): e.findtext("second") for e in item.findall("Inputs_map/item")}
        node = {"name": name, "plugin": item.findtext("Plugin_id"), "inputs": inputs}
        for knob in item.findall("item"):
            key, value = knob.findtext("Name") or "", knob.findtext("item/Value") or ""
            if key == "filename" and value:
                node["file"] = value
            if value and re.search(r"callback|^(on|after|before)[A-Z]", key) and knob.findtext("Type") == "String":
                scripts.append(f"{name}.{key}")
        if any((e.text or "").strip() for knob in item.findall("item") for e in knob.iter("Expression")):
            scripts.append(f"{name}: expressões")
        nodes.append(node)
    return {"path": str(p), "nodes": nodes, "embedded_scripts": scripts}
