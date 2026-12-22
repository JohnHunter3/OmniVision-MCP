"""Cenas 3D no Blender a partir de uma descrição em JSON: criar, renderizar, inspecionar e exportar.

O JSON do cliente é validado aqui e entregue como arquivo de dados a `bridges/blender_build.py`;
nada do que vem de fora vira código. Unidades: metros, graus, segundos; cores "#rrggbb" ou [r,g,b] (sRGB 0..1).
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
import textwrap
import threading
from pathlib import Path

from . import projects
from .capabilities import blender_path
from .core import OmniError, config, current_job, ffmpeg_input, gpu_usable, heavy_slot, report, run, safe_output, safe_path, tool

SCRIPT = Path(__file__).parent / "bridges" / "blender_build.py"
MAX_OBJECTS, MAX_PARTICLES, MAX_FRAMES, MAX_SIZE = 200, 5000, 3600, 4096
FORMATS = ("mp4", "png", "exr", "webm_alpha", "mov_alpha")
EXPORTS = ("glb", "gltf", "obj", "fbx")
EASINGS = ("constant", "linear", "smooth", "ease_in", "ease_out", "ease_in_out", "back", "bounce", "elastic")
KINDS = ("title_3d", "logo_3d", "lower_third", "counter", "bar_chart", "kinetic_text", "particles_background")
PRIMITIVES = ("cube", "sphere", "cylinder", "cone", "torus", "plane")
TYPES = (*PRIMITIVES, "text", "svg", "import", "empty", "counter")
FONTS = {"sans": "/usr/share/fonts/noto/NotoSans-Regular.ttf", "sans-bold": "/usr/share/fonts/noto/NotoSans-Bold.ttf",
         "sans-black": "/usr/share/fonts/noto/NotoSans-Black.ttf"}
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".exr", ".hdr"}


# --------------------------------------------------------------------------- validação
def _fail(where: str, expected: str):
    raise OmniError(f"Campo '{where}' inválido: esperado {expected}.")


def _dict(v, where: str, allowed: tuple) -> dict:
    if not isinstance(v, dict):
        _fail(where, "um objeto JSON")
    unknown = sorted(map(str, set(v) - set(allowed)))
    if unknown:
        raise OmniError(f"Campo desconhecido em '{where}': {', '.join(unknown)}. Aceitos: {', '.join(allowed)}.")
    return v


def _list(v, where: str, most: int) -> list:
    if not isinstance(v, list) or len(v) > most:
        _fail(where, f"uma lista com no máximo {most} itens")
    return v


def _num(v, where: str, lo: float, hi: float, integer: bool = False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi or (integer and v != int(v)):
        _fail(where, f"um número {'inteiro ' if integer else ''}entre {lo} e {hi}")
    return int(v) if integer else float(v)


def _str(v, where: str, most: int = 500) -> str:
    if not isinstance(v, str) or not v.strip() or len(v) > most or "\0" in v:
        _fail(where, f"um texto de 1 a {most} caracteres")
    return v


def _choice(v, where: str, options: tuple):
    if v not in options:
        _fail(where, "um de: " + ", ".join(map(str, options)))
    return v


def _vec(v, where: str, lo: float = -1e4, hi: float = 1e4, n: int = 3) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != n:
        _fail(where, f"uma lista de {n} números")
    return [_num(x, where, lo, hi) for x in v]


def _color(v, where: str) -> list[float]:
    """sRGB -> linear, que é o que o Blender usa internamente."""
    if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        rgb = [int(v[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    elif isinstance(v, (list, tuple)):
        rgb = _vec(v, where, 0, 1)
    else:
        _fail(where, 'uma cor "#rrggbb" ou [r,g,b] de 0 a 1')
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]


def _file(v, where: str, kinds: set[str]) -> str:
    return str(safe_path(_str(v, where, 4096), kinds))


def _font(v, where: str) -> str:
    if v is None or v in FONTS:
        path = Path(FONTS[v or "sans-bold"])
        return str(path) if path.is_file() else ""  # sem a fonte do sistema: a embutida do Blender
    return _file(v, where, {".ttf", ".otf"})


def _model(v, where: str) -> str:
    """glTF/OBJ apontam outros arquivos: só se aceita o que fica na própria pasta do modelo."""
    path = Path(_file(v, where, {".glb", ".gltf", ".obj"}))
    refs: list[str] = []
    try:
        if path.suffix.lower() == ".gltf":
            data = json.loads(path.read_text(encoding="utf-8"))
            refs = [x["uri"] for k in ("buffers", "images") for x in data.get(k, []) if "uri" in x]
        elif path.suffix.lower() == ".obj":
            for line in path.read_text(errors="replace").splitlines():
                if line.startswith("mtllib "):
                    name = line[7:].strip()
                    refs.append(name)
                    mtl = path.parent / name
                    if mtl.is_file() and mtl.resolve().is_relative_to(path.parent):
                        refs += [ln.split()[-1] for ln in mtl.read_text(errors="replace").splitlines()
                                 if ln.strip().lower().startswith(("map_", "bump", "disp", "decal", "refl")) and ln.split()[1:]]
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise OmniError(f"Modelo ilegível: {path.name} ({type(exc).__name__})") from exc
    for ref in refs:
        if not ref.startswith("data:") and ("://" in ref or not (path.parent / ref).resolve().is_relative_to(path.parent)):
            raise OmniError(f"{path.name} referencia um arquivo fora da própria pasta: {ref}")
    return str(path)


MATERIAL_KEYS = ("base_color", "metallic", "roughness", "emission", "emission_strength", "transmission", "ior",
                 "alpha", "texture", "procedural", "flat")


def _material(m, where: str) -> dict:
    m = _dict(m, where, MATERIAL_KEYS)
    out = {"base_color": _color(m.get("base_color", "#b4b4bc"), f"{where}.base_color"),
           "emission": None if m.get("emission") is None else _color(m["emission"], f"{where}.emission"),
           "texture": _file(m["texture"], f"{where}.texture", IMAGES) if m.get("texture") else None,
           "flat": bool(m.get("flat", False)), "procedural": None}
    for key, default, hi in (("metallic", 0, 1), ("roughness", 0.45, 1), ("emission_strength", 1, 1000),
                             ("transmission", 0, 1), ("ior", 1.45, 4), ("alpha", 1, 1)):
        out[key] = _num(m.get(key, default), f"{where}.{key}", 0, hi)
    if m.get("procedural"):
        p = _dict(m["procedural"], f"{where}.procedural", ("type", "color2", "scale", "bump"))
        out["procedural"] = {"type": _choice(p.get("type"), f"{where}.procedural.type", ("noise", "wave", "brick")),
                             "color2": _color(p.get("color2", "#202024"), f"{where}.procedural.color2"),
                             "scale": _num(p.get("scale", 5), f"{where}.procedural.scale", 0.01, 500),
                             "bump": _num(p.get("bump", 0), f"{where}.procedural.bump", 0, 1)}
    return out


def _frame(k: dict, where: str, fps: int, frames: int) -> int:
    if "time" in k:
        return min(frames, round(_num(k["time"], f"{where}.time", 0, 3600) * fps) + 1)
    if "frame" in k:
        return _num(k["frame"], f"{where}.frame", 1, frames, True)
    _fail(where, "'time' (segundos) ou 'frame'")


def _modifier(m, where: str) -> dict:
    kind = _choice(_dict(m, where, ("type", "count", "offset", "width", "segments", "levels", "axis")).get("type"),
                   f"{where}.type", ("array", "bevel", "subsurf", "mirror"))
    if kind == "array":
        return {"type": kind, "count": _num(m.get("count", 3), f"{where}.count", 1, 100, True),
                "offset": _vec(m.get("offset", [1.2, 0, 0]), f"{where}.offset", -100, 100)}
    if kind == "bevel":
        return {"type": kind, "width": _num(m.get("width", 0.05), f"{where}.width", 0, 100),
                "segments": _num(m.get("segments", 3), f"{where}.segments", 1, 10, True)}
    if kind == "subsurf":
        return {"type": kind, "levels": _num(m.get("levels", 2), f"{where}.levels", 1, 3, True)}
    return {"type": kind, "axis": _choice(m.get("axis", "x"), f"{where}.axis", ("x", "y", "z", "xy", "xz", "yz", "xyz"))}


OBJECT_KEYS = ("name", "type", "location", "rotation", "scale", "size", "material", "text", "font", "extrude", "bevel",
               "align", "path", "fit", "origin", "modifiers", "keyframes", "easing", "physics", "visible",
               "from", "to", "decimals", "prefix", "suffix", "decimal_comma", "start_time", "end_time")


def _object(o, i: int, mats: dict, fps: int, frames: int) -> dict:
    where = f"objects[{i}]"
    o = _dict(o, where, OBJECT_KEYS)
    kind = _choice(o.get("type"), f"{where}.type", TYPES)
    scale = o.get("scale", 1)
    out = {"type": kind, "name": _str(o.get("name", f"{kind}{i + 1}"), f"{where}.name", 60),
           "location": _vec(o.get("location", [0, 0, 0]), f"{where}.location"),
           "rotation": _vec(o.get("rotation", [0, 0, 0]), f"{where}.rotation", -36000, 36000),
           "scale": _vec(scale if isinstance(scale, list) else [scale] * 3, f"{where}.scale", 0.0001, 1000),
           "size": _num(o.get("size", {"text": 1, "counter": 1, "svg": 4}.get(kind, 2)), f"{where}.size", 0.001, 1000),
           "origin": _choice(o.get("origin", "center"), f"{where}.origin", ("center", "base")),
           "easing": _choice(o.get("easing", "smooth"), f"{where}.easing", EASINGS),
           "modifiers": [_modifier(m, f"{where}.modifiers[{j}]")
                         for j, m in enumerate(_list(o.get("modifiers", []), f"{where}.modifiers", 6))],
           "fit": _vec(o["fit"], f"{where}.fit", 0.01, 1e4, 2) if o.get("fit") else None, "visible": None}
    if math.prod(m.get("count", 1) * (2 ** len(m.get("axis", ""))) for m in out["modifiers"]) > 1000:
        _fail(f"{where}.modifiers", "no máximo 1000 cópias somando array e mirror")
    mat = o.get("material")
    if isinstance(mat, dict):
        mats[f"mat_{out['name']}"] = _material(mat, f"{where}.material")
        mat = f"mat_{out['name']}"
    elif mat is not None:
        _choice(mat, f"{where}.material", tuple(mats))
    out["material"] = mat
    if kind in ("text", "svg", "counter"):
        out["extrude"] = _num(o.get("extrude", 0.05 if kind == "svg" else 0), f"{where}.extrude", 0, 100)
        out["bevel"] = _num(o.get("bevel", 0), f"{where}.bevel", 0, 10)
    if kind in ("text", "counter"):
        out["font"] = _font(o.get("font"), f"{where}.font")
    if kind == "text":
        out["text"] = _str(o.get("text"), f"{where}.text")
        out["align"] = _choice(o.get("align", "center"), f"{where}.align", ("left", "center", "right"))
    elif kind in ("svg", "import"):
        out["path"] = _file(o.get("path"), f"{where}.path", {".svg"}) if kind == "svg" else _model(o.get("path"), f"{where}.path")
    elif kind == "counter":
        out["from"], out["to"] = (_num(o.get(k, d), f"{where}.{k}", -1e9, 1e9) for k, d in (("from", 0), ("to", 100)))
        out["decimals"] = _num(o.get("decimals", 0), f"{where}.decimals", 0, 4, True)
        out["prefix"], out["suffix"] = (str(o.get(k, ""))[:20] for k in ("prefix", "suffix"))
        out["decimal_comma"] = bool(o.get("decimal_comma", True))
        start = _num(o.get("start_time", 0), f"{where}.start_time", 0, 3600)
        end = _num(o.get("end_time", frames / fps * 0.75), f"{where}.end_time", start, 3600)
        out["start_frame"], out["end_frame"] = round(start * fps) + 1, max(2, round(end * fps))
        if mat is None:
            mats["mat_contador"] = _material({"base_color": "#ffffff", "flat": True}, where)
            out["material"] = "mat_contador"
    if o.get("visible") is not None:
        a, b = _vec(o["visible"], f"{where}.visible", 0, 3600, 2)
        out["visible"] = [min(frames, round(a * fps) + 1), min(frames, max(round(a * fps) + 1, round(b * fps)))]
    keys = []
    for j, k in enumerate(_list(o.get("keyframes", []), f"{where}.keyframes", 500)):
        at = f"{where}.keyframes[{j}]"
        k = _dict(k, at, ("time", "frame", "location", "rotation", "scale", "emission_strength"))
        item = {"frame": _frame(k, at, fps, frames)}
        if "location" in k:
            item["location"] = _vec(k["location"], f"{at}.location")
        if "rotation" in k:
            item["rotation"] = _vec(k["rotation"], f"{at}.rotation", -36000, 36000)
        if "scale" in k:  # multiplica a escala do objeto
            s = k["scale"]
            item["scale"] = _vec(s if isinstance(s, list) else [s] * 3, f"{at}.scale", 0, 1000)
        if "emission_strength" in k:
            item["emission_strength"] = _num(k["emission_strength"], f"{at}.emission_strength", 0, 1000)
        keys.append(item)
    out["keyframes"] = keys
    out["physics"] = None
    if o.get("physics"):
        at = f"{where}.physics"
        p = _dict(o["physics"], at, ("type", "mass", "friction", "bounce", "shape"))
        if kind not in (*PRIMITIVES, "text"):
            _fail(at, "física apenas em " + ", ".join((*PRIMITIVES, "text")))
        out["physics"] = {"type": _choice(p.get("type"), f"{at}.type", ("active", "passive")),
                          "mass": _num(p.get("mass", 1), f"{at}.mass", 0.001, 1e5),
                          "friction": _num(p.get("friction", 0.5), f"{at}.friction", 0, 1),
                          "bounce": _num(p.get("bounce", 0.1), f"{at}.bounce", 0, 1),
                          "shape": _choice(p.get("shape"), f"{at}.shape", (None, "box", "sphere", "convex_hull", "mesh"))}
        if out["physics"]["type"] == "active" and keys:
            _fail(at, "keyframes ou física ativa, não os dois")
    return out


SPEC_KEYS = ("fps", "size", "duration", "world", "view", "transparent", "materials", "objects", "lights", "camera",
             "particles", "scatter", "radial", "rigs", "physics", "preview_time")


def validate_spec(spec: dict) -> dict:
    """Valida e completa a descrição da cena. Erros dizem o campo e o que é aceito."""
    spec = _dict(spec, "spec", SPEC_KEYS)
    fps = _num(spec.get("fps", 30), "fps", 1, 120, True)
    size = [_num(v, "size", 16, MAX_SIZE, True) for v in _vec(spec.get("size", [1080, 1920]), "size", 16, MAX_SIZE, 2)]
    size = [v - v % 2 for v in size]
    duration = _num(spec.get("duration", 4), "duration", 0.01, 600)
    frames = max(1, round(duration * fps))
    if frames > MAX_FRAMES:
        raise OmniError(f"Cena com {frames} quadros; o limite é {MAX_FRAMES} (reduza duration ou fps).")
    w = _dict(spec.get("world", {}), "world", ("color", "gradient", "hdri", "strength"))
    world = {"strength": _num(w.get("strength", 1), "world.strength", 0, 100),
             "color": _color(w.get("color", "#15151c"), "world.color")}
    if w.get("gradient"):
        if not isinstance(w["gradient"], list) or len(w["gradient"]) != 2:
            _fail("world.gradient", "duas cores [topo, base]")
        world["gradient"] = [_color(c, "world.gradient") for c in w["gradient"]]
    if w.get("hdri"):
        world["hdri"] = _file(w["hdri"], "world.hdri", {".hdr", ".exr"})

    raw = spec.get("materials", {})
    if not isinstance(raw, dict) or len(raw) > 100:
        _fail("materials", "um objeto {nome: material} com até 100 materiais")
    mats = {_str(k, "materials", 60): _material(v, f"materials.{k}") for k, v in raw.items()}
    objects = [_object(o, i, mats, fps, frames) for i, o in enumerate(_list(spec.get("objects", []), "objects", MAX_OBJECTS))]
    names = [o["name"] for o in objects]
    if len(set(names)) != len(names):
        _fail("objects", "nomes únicos")

    def ref(v, where):
        return _choice(v, where, tuple(names))

    total = 0
    parts = []
    for i, p in enumerate(_list(spec.get("particles", []), "particles", 8)):
        at = f"particles[{i}]"
        p = _dict(p, at, ("emitter", "instance", "count", "start_time", "end_time", "lifetime", "velocity", "random",
                          "brownian", "gravity", "size", "size_random", "seed", "show_emitter"))
        start = _num(p.get("start_time", 0), f"{at}.start_time", 0, 600)
        end = _num(p.get("end_time", frames / fps), f"{at}.end_time", start, 600)
        item = {"emitter": ref(p.get("emitter"), f"{at}.emitter"),
                "instance": ref(p["instance"], f"{at}.instance") if p.get("instance") else None,
                "count": _num(p.get("count", 200), f"{at}.count", 1, MAX_PARTICLES, True),
                "start_frame": round(start * fps) + 1, "end_frame": round(end * fps) + 1,
                "lifetime": max(1, round(_num(p.get("lifetime", frames / fps), f"{at}.lifetime", 0.01, 600) * fps)),
                "show_emitter": bool(p.get("show_emitter", False)),
                "seed": _num(p.get("seed", i), f"{at}.seed", 0, 100000, True)}
        for key, default, lo, hi in (("velocity", 1, -100, 100), ("random", 0.3, 0, 100), ("brownian", 0, 0, 100),
                                     ("gravity", 1, -1, 1), ("size", 0.1, 0.001, 100), ("size_random", 0.3, 0, 1)):
            item[key] = _num(p.get(key, default), f"{at}.{key}", lo, hi)
        total += item["count"]
        parts.append(item)
    scatter = []
    for i, s in enumerate(_list(spec.get("scatter", []), "scatter", 8)):
        at = f"scatter[{i}]"
        s = _dict(s, at, ("surface", "instance", "count", "density", "scale", "random_scale", "seed"))
        item = {"name": f"scatter{i + 1}", "surface": ref(s.get("surface"), f"{at}.surface"),
                "instance": ref(s.get("instance"), f"{at}.instance"),
                "count": _num(s["count"], f"{at}.count", 1, MAX_PARTICLES, True) if "count" in s else 0,
                "density": _num(s.get("density", 5), f"{at}.density", 0.001, 100),
                "scale": _num(s.get("scale", 1), f"{at}.scale", 0.001, 100),
                "random_scale": _num(s.get("random_scale", 0.3), f"{at}.random_scale", 0, 1),
                "seed": _num(s.get("seed", i), f"{at}.seed", 0, 100000, True)}
        surface = objects[names.index(item["surface"])]
        if item["surface"] == item["instance"]:
            _fail(f"{at}.instance", "um objeto diferente da superfície")
        approx = item["count"] or item["density"] * (surface["size"] * max(surface["scale"])) ** 2 * 6
        if approx > MAX_PARTICLES:
            _fail(f"{at}.density", f"no máximo ~{MAX_PARTICLES} instâncias (use 'count')")
        total += int(approx)
        scatter.append(item)
    if total > MAX_PARTICLES * 2:
        raise OmniError(f"Partículas e instâncias demais ({total}); o limite somado é {MAX_PARTICLES * 2}.")
    radial = []
    for i, s in enumerate(_list(spec.get("radial", []), "radial", 8)):
        at = f"radial[{i}]"
        s = _dict(s, at, ("name", "instance", "count", "radius", "location", "rotation", "turns"))
        radial.append({"name": _str(s.get("name", f"radial{i + 1}"), f"{at}.name", 60),
                       "instance": ref(s.get("instance"), f"{at}.instance"),
                       "count": _num(s.get("count", 8), f"{at}.count", 3, MAX_OBJECTS, True),
                       "radius": _num(s.get("radius", 3), f"{at}.radius", 0.01, 1000),
                       "location": _vec(s.get("location", [0, 0, 0]), f"{at}.location"),
                       "rotation": _vec(s.get("rotation", [0, 0, 0]), f"{at}.rotation", -36000, 36000),
                       "turns": _num(s.get("turns", 0), f"{at}.turns", -100, 100)})
    rigs = []
    for i, r in enumerate(_list(spec.get("rigs", []), "rigs", 8)):
        at = f"rigs[{i}]"
        r = _dict(r, at, ("name", "mesh", "bones", "length", "radius", "location", "material", "bend", "keyframes"))
        bones = _num(r.get("bones", 4), f"{at}.bones", 2, 32, True)
        keys = []
        for j, k in enumerate(_list(r.get("keyframes", []), f"{at}.keyframes", 500)):
            kat = f"{at}.keyframes[{j}]"
            k = _dict(k, kat, ("time", "frame", "bone", "rotation"))
            keys.append({"frame": _frame(k, kat, fps, frames), "bone": _num(k.get("bone", 0), f"{kat}.bone", 0, bones - 1, True),
                         "rotation": _vec(k.get("rotation"), f"{kat}.rotation", -360, 360)})
        rigs.append({"name": _str(r.get("name", f"rig{i + 1}"), f"{at}.name", 60), "bones": bones, "keyframes": keys,
                     "mesh": ref(r["mesh"], f"{at}.mesh") if r.get("mesh") else None,
                     "length": _num(r.get("length", 3), f"{at}.length", 0.1, 100),
                     "radius": _num(r.get("radius", 0.3), f"{at}.radius", 0.01, 50),
                     "location": _vec(r.get("location", [0, 0, 0]), f"{at}.location"),
                     "material": _choice(r["material"], f"{at}.material", tuple(mats)) if r.get("material") else None,
                     "bend": _num(r.get("bend", 20), f"{at}.bend", -90, 90)})
    ph = _dict(spec.get("physics", {}), "physics", ("substeps",))

    c = _dict(spec.get("camera", {}), "camera", ("location", "target", "lens", "dof", "preset", "amount", "keyframes", "easing"))
    cam = {"location": _vec(c.get("location", [7, -9, 5]), "camera.location"),
           "target": _vec(c.get("target", [0, 0, 0]), "camera.target"),
           "lens": _num(c.get("lens", 50), "camera.lens", 1, 1000),
           "preset": _choice(c.get("preset"), "camera.preset", (None, "orbit", "dolly", "push_in", "pan")),
           "easing": _choice(c.get("easing", "smooth"), "camera.easing", EASINGS), "dof": None, "keyframes": []}
    if math.dist(cam["location"], cam["target"]) < 0.01:
        _fail("camera.location", "uma posição diferente de camera.target")
    default = {"orbit": 60, "dolly": 0.35, "push_in": 0.12, "pan": 2}.get(cam["preset"], 0)
    cam["amount"] = _num(c.get("amount", default), "camera.amount", -360, 360)
    if c.get("dof"):
        d = _dict(c["dof"], "camera.dof", ("fstop", "distance"))
        cam["dof"] = {"fstop": _num(d.get("fstop", 1.4), "camera.dof.fstop", 0.1, 64),
                      "distance": _num(d["distance"], "camera.dof.distance", 0.01, 1e5) if "distance" in d else None}
    for j, k in enumerate(_list(c.get("keyframes", []), "camera.keyframes", 500)):
        at = f"camera.keyframes[{j}]"
        k = _dict(k, at, ("time", "frame", "location", "target", "lens"))
        item = {"frame": _frame(k, at, fps, frames)}
        for key in ("location", "target"):
            if key in k:
                item[key] = _vec(k[key], f"{at}.{key}")
        if "lens" in k:
            item["lens"] = _num(k["lens"], f"{at}.lens", 1, 1000)
        cam["keyframes"].append(item)

    return {"fps": fps, "size": size, "frames": frames, "world": world, "materials": mats, "objects": objects,
            "view": _choice(spec.get("view", "agx"), "view", ("agx", "standard")),
            "transparent": bool(spec.get("transparent", False)), "particles": parts, "scatter": scatter,
            "radial": radial, "rigs": rigs, "camera": cam,
            "physics": {"substeps": _num(ph.get("substeps", 10), "physics.substeps", 1, 100, True)},
            "lights": _lights(spec.get("lights", "three_point"), cam),
            "preview_time": _num(spec.get("preview_time", duration / 2), "preview_time", 0, 600)}


def _lights(v, cam: dict) -> list[dict]:
    if v == "three_point":
        t, c = cam["target"], cam["location"]
        d = max(math.dist(t, c) * 0.6, 3)
        base = math.atan2(c[1] - t[1], c[0] - t[0])
        out = []
        for azimuth, elevation, power, color in ((-40, 35, 14, "#fff1e0"), (50, 12, 4, "#dce8ff"), (155, 45, 18, "#ffffff")):
            a, e = base + math.radians(azimuth), math.radians(elevation)
            pos = [t[0] + d * math.cos(e) * math.cos(a), t[1] + d * math.cos(e) * math.sin(a), t[2] + d * math.sin(e)]
            out.append({"type": "area", "location": pos, "target": t, "energy": power * d * d,
                        "color": _color(color, "lights"), "size": d / 3})
        return out
    if not isinstance(v, list):
        _fail("lights", '"three_point" ou uma lista de luzes')
    out = []
    for i, light in enumerate(_list(v, "lights", 32)):
        at = f"lights[{i}]"
        light = _dict(light, at, ("type", "location", "target", "energy", "color", "size"))
        kind = _choice(light.get("type"), f"{at}.type", ("area", "sun", "point", "spot"))
        out.append({"type": kind, "location": _vec(light.get("location", [4, -4, 6]), f"{at}.location"),
                    "target": _vec(light.get("target", cam["target"]), f"{at}.target"),
                    "energy": _num(light.get("energy", 3 if kind == "sun" else 800), f"{at}.energy", 0, 1e7),
                    "color": _color(light.get("color", "#ffffff"), f"{at}.color"),
                    "size": _num(light.get("size", 1), f"{at}.size", 0, 1000)})
    return out


# --------------------------------------------------------------------------- execução
def _blender(job: dict, blend: Path | None = None) -> dict:
    exe = blender_path()
    if not exe:
        raise OmniError("Blender não encontrado. Instale-o ou rode 'omnivision doctor'.")
    with tempfile.TemporaryDirectory(dir=config().cache_dir) as tmp:
        job_file, out = Path(tmp) / "job.json", Path(tmp) / "report.json"
        job_file.write_text(json.dumps(job))
        cmd = [exe, "-b", "--factory-startup", "--disable-autoexec"]
        cmd += [str(blend)] if blend else []
        cmd += ["--python-exit-code", "3", "-P", str(SCRIPT), "--", str(job_file), str(out)]
        with heavy_slot():
            result = run(cmd, check=False)
        data = json.loads(out.read_text()) if out.is_file() else {}
    if result.returncode != 0 or "error" in data or not data:
        tail = result.stderr.decode(errors="replace").strip().splitlines()[-3:]
        raise OmniError("Blender falhou: " + (data.get("error") or " | ".join(tail) or f"código {result.returncode}"))
    return data


def _target(project: str, sub: str, name: str) -> Path:
    """Caminho novo de saída (no projeto ou nas exportações); nunca reaproveita um existente."""
    if project:
        return safe_output(projects.out_file(project, sub, name))
    base = config().exports_dir / "blender"
    path, i = base / name, 2
    while path.exists():
        path = base / f"{Path(name).stem}_{i}{Path(name).suffix}"
        i += 1
    return safe_output(path)


def create_blender_scene(spec: dict, project: str = "", name: str = "cena", preview: bool = True) -> dict:
    """Monta a cena, salva um .blend editável (arquivos embutidos, simulações assadas) e uma prévia PNG."""
    clean = validate_spec(spec)
    stem = projects.slug(name)
    blend = _target(project, "editable", f"{stem}.blend")
    png = _target(project, "previews", f"{blend.stem}.png") if preview else None
    report(0.05, "montando a cena no Blender")
    data = _blender({"mode": "build", "spec": clean, "blend": str(blend), "preview": str(png) if png else None,
                     "preview_scale": min(100, max(1, round(96000 / max(clean["size"])))),
                     "preview_frame": min(clean["frames"], round(clean["preview_time"] * clean["fps"]) + 1)})
    if not blend.is_file() or (png and not png.is_file()):
        raise OmniError("O Blender não gravou o .blend ou a prévia.")
    report(1.0, "cena criada")
    if project:
        projects.log_event(project, "cena 3D criada", file=blend.name)
    return {"blend": str(blend), "preview": str(png) if png else None, "frames": clean["frames"], "fps": clean["fps"],
            "size": clean["size"], "objects": data["objects"], "materials": data["materials"],
            "instances": data["instances"], "warnings": data["warnings"]}


def _probe(path: Path) -> tuple[int, int, int]:
    out = run([tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
               "stream=width,height,nb_read_packets", "-of", "json", *ffmpeg_input(path)]).stdout
    s = json.loads(out)["streams"][0]
    return int(s["width"]), int(s["height"]), int(s["nb_read_packets"])


def _watch(folder: Path, total: int, stop: threading.Event, job) -> None:
    while not stop.wait(0.5):
        if job.progress and total:
            done = sum(1 for _ in folder.iterdir())
            job.progress(min(0.9, 0.05 + 0.85 * done / total), f"quadro {done}/{total}")


def render_blender(blend: str, project: str = "", start: int | None = None, end: int | None = None, engine: str = "eevee",
                   samples: int | None = None, scale: int = 100, fmt: str = "mp4", still: int | None = None) -> dict:
    """Renderiza um .blend: vídeo (mp4, webm_alpha, mov_alpha), sequência png/exr ou um quadro (`still`)."""
    source = safe_path(blend, {".blend"})
    _choice(engine, "engine", ("eevee", "cycles"))
    _choice(fmt, "fmt", FORMATS)
    scale = _num(scale, "scale", 1, 400, True)
    samples = None if samples is None else _num(samples, "samples", 1, 4096, True)
    for key, value in (("start", start), ("end", end), ("still", still)):
        if value is not None:
            _num(value, key, 0, 1_000_000, True)
    info = inspect_blend(str(source))
    if max(info["size"]) * scale / 100 > MAX_SIZE:
        raise OmniError(f"Resolução acima de {MAX_SIZE} px; reduza 'scale'.")
    first = still if still is not None else info["frame_start"] if start is None else start
    last = still if still is not None else info["frame_end"] if end is None else end
    if not 0 < last - first + 1 <= MAX_FRAMES:
        raise OmniError(f"Intervalo de quadros inválido: {first}..{last} (máximo {MAX_FRAMES}).")
    single = still is not None
    sequence = fmt in ("png", "exr") and not single
    ext = "exr" if fmt == "exr" else "png"
    suffix = f".{ext}" if single else "" if sequence else {"mp4": ".mp4", "webm_alpha": ".webm", "mov_alpha": ".mov"}[fmt]
    target = _target(project, "exports", f"{source.stem}{'_quadro' if single else ''}{suffix or '_quadros'}")
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".render-") as tmp, heavy_slot():
        frames_dir = Path(tmp)
        stop = threading.Event()
        watcher = threading.Thread(target=_watch, args=(frames_dir, last - first + 1, stop, current_job.get()), daemon=True)
        report(0.05, "renderizando")
        watcher.start()
        try:
            data = _blender({"mode": "render", "start": start, "end": end, "still": still, "engine": engine, "samples": samples,
                             "scale": scale, "fmt": "png" if single and fmt != "exr" else fmt, "max_frames": MAX_FRAMES,
                             "gpu": engine == "cycles" and gpu_usable(), "frames_dir": tmp}, source)
        finally:
            stop.set()
            watcher.join()
        files = sorted(frames_dir.glob(f"f*.{ext}"))
        if len(files) != data["frames"]:
            raise OmniError(f"Render incompleto: {len(files)} de {data['frames']} quadros.")
        if single:
            files[0].rename(target)
        elif sequence:
            target.mkdir()
            for f in files:
                f.rename(target / f.name)
        else:
            report(0.92, "codificando")
            codec = {"mp4": ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
                     "webm_alpha": ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "24", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0"],
                     "mov_alpha": ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"]}[fmt]
            try:
                run([tool("ffmpeg"), "-v", "error", "-n", "-framerate", f"{data['fps']:.6f}", "-i", str(frames_dir / "f%05d.png"),
                     *codec, str(target)])
                width, height, count = _probe(target)
            except (OmniError, subprocess.SubprocessError):
                target.unlink(missing_ok=True)
                raise
            if count != data["frames"] or [width, height] != data["size"]:
                target.unlink(missing_ok=True)
                raise OmniError(f"Vídeo inconsistente: {count} quadros {width}x{height}; "
                                f"esperado {data['frames']} {data['size']}.")
    report(1.0, "render concluído")
    if project:
        projects.log_event(project, "render 3D", file=target.name, frames=data["frames"])
    return {"output": str(target), "format": ext if single else fmt, "frames": data["frames"], "size": data["size"], "fps": data["fps"],
            "device": data["device"], "alpha": data["alpha"], "warnings": data["warnings"]}


def inspect_blend(path: str) -> dict:
    """Cenas, objetos, materiais, animação e arquivos ausentes; scripts embutidos não são executados."""
    source = safe_path(path, {".blend"})
    return {"blend": str(source)} | _blender({"mode": "inspect"}, source)


def export_scene(blend: str, fmt: str = "glb", project: str = "") -> dict:
    """Exporta para glb/gltf/obj/fbx e confere reabrindo o resultado em um Blender limpo."""
    source = safe_path(blend, {".blend"})
    _choice(fmt, "fmt", EXPORTS)
    if fmt == "glb":
        target = _target(project, "exports", f"{source.stem}.glb")
    else:  # formatos com arquivos auxiliares ganham uma pasta própria
        folder = _target(project, "exports", f"{source.stem}_{fmt}")
        folder.mkdir()
        target = folder / f"{source.stem}.{fmt}"
    report(0.1, "exportando")
    out = _blender({"mode": "export", "fmt": fmt, "target": str(target)}, source)
    if not target.is_file() or not target.stat().st_size:
        raise OmniError("A exportação não gerou o arquivo.")
    report(0.6, "conferindo a exportação")
    check = _blender({"mode": "verify", "target": str(target)})
    if not check["meshes"]:
        raise OmniError("O arquivo exportado não tem geometria ao ser reaberto.")
    report(1.0, "exportado")
    return {"output": str(target), "format": fmt, "size_mb": round(target.stat().st_size / 1e6, 3),
            "reopened": {k: check[k] for k in ("objects", "meshes", "polygons")}, "warnings": out["warnings"]}


# -------------------------------------------------------------------- motion graphics
PALETTE = ["#0d1020", "#ff7a2f", "#f6f4ef"]  # fundo, destaque, texto


def _shade(color: str, k: float) -> str:
    rgb = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{min(255, max(0, round(c * k if k < 1 else c + (255 - c) * (k - 1)))):02x}" for c in rgb)


def _text(name: str, text: str, size: float, at: list, fit: list, mat: str, **extra) -> dict:
    return {"name": name, "type": "text", "text": text, "size": size, "location": at, "rotation": [90, 0, 0],
            "fit": fit, "material": mat} | extra


def _pop(start: float, base: list, rise: float = 0.0, length: float = 0.5) -> list:
    """Entrada: cresce (e opcionalmente sobe) até a posição final."""
    return [{"time": start, "location": [base[0], base[1], base[2] - rise], "scale": 0.001},
            {"time": start + length, "location": base, "scale": 1}]


def _box(name: str, at: list, dims: list, mat: str, **extra) -> dict:
    return {"name": name, "type": "cube", "size": 1, "location": at, "scale": dims, "material": mat} | extra


def _svg_is_dark(path: str) -> bool:
    text = safe_path(path, {".svg"}).read_text(errors="replace")
    fills = re.findall(r"fill\s*[:=]\s*[\"']?\s*(#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3}\b|white|black)", text)

    def light(c: str) -> float:
        if not c.startswith("#"):
            return float(c == "white")
        h = c[1:] if len(c) == 7 else "".join(x * 2 for x in c[1:])
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        return 0.21 * r + 0.72 * g + 0.07 * b

    return max(map(light, fills), default=0.0) < 0.3


def motion_spec(kind: str, text: str = "", subtitle: str = "", items: list | None = None, colors: list | None = None,
                duration: float = 4, size: tuple = (1080, 1920), transparent: bool = False) -> dict:
    """Spec pronta para cada tipo de motion graphic (pode ser ajustada antes de criar a cena)."""
    _choice(kind, "kind", KINDS)
    duration = _num(duration, "duration", 0.5, 60)
    width_px, height_px = (_num(v, "size", 16, MAX_SIZE, True) for v in _vec(list(size), "size", 16, MAX_SIZE, 2))
    given = _list(colors or [], "colors", 3)
    for c in given:
        if not isinstance(c, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", c):
            _fail("colors", 'até 3 cores "#rrggbb": [fundo, destaque, texto]')
    bg, accent, ink = (given + PALETTE[len(given):])[:3]
    text, subtitle = str(text or "").strip(), str(subtitle or "").strip()
    if len(text) > 200 and kind != "logo_3d" or len(subtitle) > 200:
        _fail("text", "no máximo 200 caracteres")
    lens = 70.0
    w = 10.0
    h = w * height_px / width_px
    dist = max(w, h) * lens / 36  # a maior dimensão do quadro corresponde ao sensor
    portrait = h > w
    spec = {"size": [width_px, height_px], "fps": 30, "duration": duration, "view": "standard", "transparent": transparent,
            "world": {"gradient": [_shade(bg, 1.12), _shade(bg, 0.45)]},
            "camera": {"location": [0, -dist, 0], "target": [0, 0, 0], "lens": lens},
            "materials": {"destaque": {"base_color": accent, "flat": True}, "texto": {"base_color": ink, "flat": True},
                          "painel": {"base_color": _shade(bg, 1.14), "flat": True},
                          "destaque3d": {"base_color": accent, "metallic": 0.25, "roughness": 0.38},
                          "lateral": {"base_color": ink, "metallic": 0.1, "roughness": 0.35}},
            "lights": [], "objects": [], "preview_time": duration * 0.8}
    objects = spec["objects"]
    studio = [{"type": "sun", "location": [-5, -10, 7], "energy": 2.6, "color": "#fff2e4", "size": 25},
              {"type": "sun", "location": [8, -6, 1], "energy": 0.8, "color": "#cfe0ff", "size": 40},
              {"type": "sun", "location": [3, 4, 9], "energy": 3.0, "size": 10}]
    enter = min(0.9, duration * 0.35)

    def wrap(value: str, chars: int) -> str:
        return textwrap.fill(value, chars, break_long_words=False) if portrait else textwrap.fill(value, chars * 2)

    if kind in ("title_3d", "logo_3d"):
        spec["lights"] = studio
        spec["camera"] |= {"preset": "push_in", "amount": 0.08}
        lift = h * 0.07 if subtitle else 0
        if kind == "title_3d":
            if not text:
                _fail("text", "o título")
            hero = _text("titulo", wrap(text, 12), min(w, h) * 0.24, [0, 0, lift], [w * 0.82, h * 0.34], "destaque3d",
                         font="sans-black", extrude=0.22, bevel=0.02)
            hero["keyframes"] = [{"time": 0, "rotation": [90, 0, -28], "scale": 0.7},
                                 {"time": enter, "rotation": [90, 0, -9], "scale": 1}]
        else:
            if not text:
                _fail("text", "o caminho de um arquivo .svg")
            lift = h * 0.1 if subtitle else 0
            hero = {"name": "logo", "type": "svg", "path": text, "size": min(w * 0.62, h * (0.42 if subtitle else 0.62)),
                    "extrude": 0.25, "bevel": 0.015,
                    "location": [0, 0, lift], "rotation": [90, 0, 0],
                    "keyframes": [{"time": 0, "rotation": [90, 0, -70], "scale": 0.5},
                                  {"time": enter, "rotation": [90, 0, -14], "scale": 1}]}
            if len(given) > 1:
                hero["material"] = "destaque3d"
            elif _svg_is_dark(text):
                spec["world"] = {"gradient": ["#f4f2ee", "#c9c7c2"]}
                spec["materials"]["texto"]["base_color"] = bg
        hero["easing"] = "ease_out"
        objects.append(hero)
        if subtitle:
            y = -h * (0.22 if kind == "logo_3d" else 0.17)
            rule = "destaque" if kind == "logo_3d" else "texto"
            objects.append(_box("linha", [0, 0, y + h * 0.07], [w * 0.22, 0.03, 0.09], rule,
                                keyframes=[{"time": enter * 0.6, "scale": [0.001, 1, 1]}, {"time": enter * 1.4, "scale": 1}],
                                easing="ease_out"))
            objects.append(_text("subtitulo", wrap(subtitle, 24), min(w, h) * 0.075, [0, 0, y], [w * 0.8, h * 0.1], "texto",
                                 keyframes=_pop(enter * 0.7, [0, 0, y], 0.6), easing="ease_out"))

    elif kind == "lower_third":
        if not text:
            _fail("text", "o nome a exibir")
        pw, ph = w * 0.82, min(w, h) * (0.22 if subtitle else 0.15)
        cx, cz = -w * 0.5 + w * 0.06 + pw / 2, -h * (0.24 if portrait else 0.3)
        left = cx - pw / 2 + 0.55
        parts = [_box("painel", [cx, 0, cz], [pw, 0.02, ph], "painel"),
                 _box("faixa", [cx - pw / 2 + 0.11, -0.05, cz], [0.22, 0.02, ph], "destaque"),
                 _text("nome", text, ph * (0.45 if subtitle else 0.56), [left, -0.1, cz + (ph * 0.17 if subtitle else 0)],
                       [pw - 0.9, ph * 0.6], "texto", align="left", font="sans-black")]
        if subtitle:
            parts.append(_text("cargo", subtitle, ph * 0.3, [left, -0.1, cz - ph * 0.24], [pw - 0.9, ph * 0.34],
                               "destaque", align="left"))
        for i, part in enumerate(parts):
            x, y, z = part["location"]
            delay = i * 0.07
            leave = max(delay + enter, duration - 0.5)
            part["keyframes"] = [{"time": delay, "location": [x - w * 1.1, y, z]},
                                 {"time": delay + enter * 0.8, "location": [x, y, z]},
                                 {"time": leave, "location": [x, y, z]},
                                 {"time": duration, "location": [x - w * 1.1, y, z]}]
            part["easing"] = "ease_in_out"
        objects.extend(parts)
        spec["preview_time"] = duration / 2

    elif kind == "counter":
        match = re.fullmatch(r"([^\d-]*)(-?\d+(?:[.,]\d+)?)(\D*)", text)
        if not match:
            _fail("text", 'um número, opcionalmente com prefixo/sufixo ("1500", "R$ 4,8", "98%")')
        prefix, number, suffix = match.groups()
        decimals = len(re.split("[.,]", number)[1]) if re.search("[.,]", number) else 0
        start = _num(items[0], "items[0]", -1e9, 1e9) if items else 0
        objects.append({"name": "contador", "type": "counter", "from": start, "to": float(number.replace(",", ".")),
                        "decimals": min(4, decimals), "prefix": prefix, "suffix": suffix, "size": min(w, h) * 0.34,
                        "font": "sans-black", "location": [0, 0, h * 0.04], "rotation": [90, 0, 0],
                        "fit": [w * 0.82, h * 0.3], "material": "texto", "end_time": duration * 0.7,
                        "keyframes": _pop(0, [0, 0, h * 0.04], length=0.35), "easing": "ease_out"})
        y = -min(w, h) * 0.17
        objects.append(_box("barra", [0, 0, y], [w * 0.5, 0.02, 0.12], "destaque", easing="ease_out",
                            keyframes=[{"time": 0, "scale": [0.001, 1, 1]}, {"time": duration * 0.7, "scale": 1}]))
        if subtitle:
            y2 = y - min(w, h) * 0.1
            objects.append(_text("legenda", wrap(subtitle, 24), min(w, h) * 0.07, [0, 0, y2], [w * 0.8, h * 0.12],
                                 "destaque", keyframes=_pop(0.2, [0, 0, y2], 0.5), easing="ease_out"))

    elif kind == "bar_chart":
        rows = []
        for i, item in enumerate(_list(items or [], "items", 10)):
            if isinstance(item, dict):
                item = [item.get("label"), item.get("value")]
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                _fail(f"items[{i}]", '{"label": texto, "value": número}')
            rows.append((_str(item[0], f"items[{i}].label", 30), _num(item[1], f"items[{i}].value", 0, 1e12)))
        if not rows or not max(v for _, v in rows):
            _fail("items", "de 1 a 10 barras com ao menos um valor positivo")
        spec["lights"] = studio
        spec["camera"] = {"location": [dist * 0.09, -dist, dist * 0.07], "target": [0, 0, 0], "lens": lens}
        slot = w * 0.84 / len(rows)
        bar, tallest, floor = min(slot * 0.68, w * 0.22), h * 0.44, -h * 0.26
        top = max(v for _, v in rows)
        if text:
            objects.append(_text("titulo", wrap(text, 18), min(w, h) * 0.1, [0, 0, h * 0.34], [w * 0.84, h * 0.13], "texto",
                                 font="sans-black", keyframes=_pop(0, [0, 0, h * 0.34], 0.5), easing="ease_out"))
        if subtitle:
            objects.append(_text("subtitulo", wrap(subtitle, 30), min(w, h) * 0.05, [0, 0, h * 0.255], [w * 0.8, h * 0.05],
                                 "destaque"))
        objects.append(_box("base", [0, 0, floor - 0.06], [w * 0.88, bar * 0.6, 0.08], "lateral"))
        spec["materials"]["apagado"] = {"base_color": _shade(ink, 0.55), "metallic": 0.2, "roughness": 0.4}
        for i, (label, value) in enumerate(rows):
            x = -w * 0.42 + slot * (i + 0.5)
            tall = max(0.04, tallest * value / top)
            t0 = 0.2 + i * min(0.18, duration * 0.4 / len(rows))
            done = min(duration, t0 + max(0.4, duration * 0.3))
            objects.append(_box(f"barra{i + 1}", [x, 0, floor], [bar, bar * 0.5, tall],
                                "destaque3d" if value == top else "apagado", origin="base", easing="ease_out",
                                modifiers=[],
                                keyframes=[{"time": t0, "scale": [1, 1, 0.001]}, {"time": done, "scale": 1}]))
            number = f"{value:,.0f}".replace(",", ".") if value == int(value) else f"{value:g}".replace(".", ",")
            objects.append(_text(f"valor{i + 1}", number, min(w, h) * 0.06, [x, -bar * 0.3, floor + tall + h * 0.028],
                                 [slot * 0.94, h * 0.05], "texto", visible=[done - 0.15, duration]))
            objects.append(_text(f"rotulo{i + 1}", wrap(label, 10), min(w, h) * 0.058,
                                 [x, -bar * 0.3, floor - h * 0.045], [slot * 0.94, h * 0.06], "texto"))

    elif kind == "kinetic_text":
        chunks = [_str(c, f"items[{i}]", 40) for i, c in enumerate(_list(items or [], "items", 40))]
        if not chunks:
            chunks = textwrap.wrap(text, 10 if portrait else 18, break_long_words=False)
        if not chunks or len(chunks) > 40:
            _fail("text", "um texto (ou items) com até 40 trechos")
        step = duration * 0.75 / len(chunks)
        if len(chunks) <= 6:  # empilhado: cada linha entra por um lado
            line = min(h * 0.62 / len(chunks), min(w, h) * 0.24)
            for i, chunk in enumerate(chunks):
                z = line * ((len(chunks) - 1) / 2 - i)
                side = -w if i % 2 == 0 else w
                t0 = i * step
                objects.append(_text(f"linha{i + 1}", chunk, line * 1.1, [0, 0, z], [w * 0.84, line * 0.82],
                                     "destaque" if i % 2 else "texto", font="sans-black", easing="ease_out",
                                     visible=[t0, duration],
                                     keyframes=[{"time": t0, "location": [side, 0, z]},
                                                {"time": t0 + min(0.45, step * 1.2), "location": [0, 0, z]}]))
        else:  # um trecho por vez, no centro
            step = duration / len(chunks)
            for i, chunk in enumerate(chunks):
                t0 = i * step
                objects.append(_text(f"palavra{i + 1}", chunk, min(w, h) * 0.26, [0, 0, 0], [w * 0.84, h * 0.3],
                                     "destaque" if i % 2 else "texto", font="sans-black", easing="back",
                                     visible=[t0, t0 + step],
                                     keyframes=[{"time": t0, "scale": 0.5}, {"time": t0 + min(0.25, step), "scale": 1}]))
            spec["preview_time"] = step * (len(chunks) - 0.5)

    else:  # particles_background
        spec["camera"]["dof"] = {"fstop": 0.12, "distance": dist}
        spec["materials"] |= {"brilho": {"base_color": accent, "flat": True},
                              "brilho2": {"base_color": _shade(accent, 1.55), "flat": True}}
        spec["world"] = {"gradient": [_shade(bg, 1.2), _shade(bg, 0.35)]}
        for i, (mat, count, radius) in enumerate((("brilho", 130, 0.085), ("brilho2", 90, 0.05))):
            objects.append({"name": f"ponto{i}", "type": "sphere", "size": 2, "material": mat, "location": [0, 0, -100]})
            objects.append({"name": f"volume{i}", "type": "cube", "size": 1, "location": [0, 0, -h * 0.06],
                            "scale": [w * 1.2, dist * 0.5, h * 1.15]})
        spec["particles"] = [{"emitter": f"volume{i}", "instance": f"ponto{i}", "count": count, "end_time": 0,
                              "lifetime": duration + 1, "velocity": 0, "random": 0.25, "brownian": 0.15, "gravity": -0.025,
                              "size": radius, "size_random": 0.75, "seed": i + 3}
                             for i, (count, radius) in enumerate(((130, 0.11), (90, 0.06)))]
        if text:
            objects.append(_text("titulo", wrap(text, 14), min(w, h) * 0.15, [0, 0, 0], [w * 0.8, h * 0.3], "texto",
                                 font="sans-black", keyframes=_pop(0.1, [0, 0, 0], 0.5, 0.8), easing="ease_out"))
    return spec


def create_motion_graphics(kind: str, text: str = "", subtitle: str = "", items: list | None = None, colors: list | None = None,
                           duration: float = 4, size: tuple = (1080, 1920), project: str = "", render: bool = False,
                           transparent: bool = False) -> dict:
    """Atalho: monta a cena de um motion graphic pronto e, se pedido, renderiza (mp4 ou webm com alfa).

    Em logo_3d, `text` é o caminho do SVG; em bar_chart, `items` = [{"label","value"}]; em counter, `text` é o
    número final (com prefixo/sufixo) e `items[0]` o inicial; colors = [fundo, destaque, texto].
    """
    spec = motion_spec(kind, text, subtitle, items, colors, duration, size, transparent)
    out = {"kind": kind} | create_blender_scene(spec, project, kind.replace("_", "-"))
    if render:
        out["render"] = render_blender(out["blend"], project, fmt="webm_alpha" if transparent else "mp4")
    return out
