#!/usr/bin/env python3
"""Desafio 2.5: vinheta com números exatos e plano medieval original, com tempo e memória medidos.

Tudo é gerado aqui, em uma pasta temporária (estúdio, cache e XDG), apagada no fim.
Critérios fixados antes de medir:
  1. vinheta de 3 cenas: 135 quadros, alfa real (há pixel transparente e opaco), número final "R$ 4,80";
  2. repetir sem mudar nada renderiza 0 cenas; mudar a duração de uma cena renderiza exatamente 1;
  3. plano medieval: 48 quadros 640x360 a 24 fps, câmera animada, .blend reaberto sem arquivos ausentes,
     GLB reaberto com geometria, primeiro e último quadro diferentes.
Uso: PYTHONPATH=src python benchmarks/motion_challenge.py
"""

import json
import os
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCENES = [{"kind": "title_3d", "text": "{titulo}", "duration": 1.5},
          {"kind": "counter", "text": "{preco}", "subtitle": "{condicao}", "duration": 1.5},
          {"kind": "lower_third", "text": "{nome}", "subtitle": "Vila de pedra", "duration": 1.5}]
DATA = {"titulo": "Feira da Vila", "preco": "R$ 4,80", "condicao": "até sábado", "nome": "Ateliê Ônix"}


def medieval() -> dict:
    stone = {"base_color": "#8d877c", "roughness": 0.9,
             "procedural": {"type": "brick", "color2": "#57524a", "scale": 3, "bump": 0.4}}
    objects = [{"name": "chao", "type": "plane", "size": 30, "material": "relva"},
               {"name": "muro", "type": "cube", "size": 1, "location": [0, 0, 1], "scale": [6, 0.6, 2], "material": "pedra"},
               {"name": "porta", "type": "cube", "size": 1, "location": [0, -0.33, 0.7], "scale": [1.1, 0.1, 1.4],
                "material": "madeira"}]
    for i, x in enumerate((-3.4, 3.4)):
        objects += [{"name": f"torre{i}", "type": "cylinder", "size": 2, "location": [x, 0, 1.8], "scale": [0.9, 0.9, 1.8],
                     "material": "pedra"},
                    {"name": f"telhado{i}", "type": "cone", "size": 2, "location": [x, 0, 4.3], "scale": [1.2, 1.2, 0.8],
                     "material": "telha"}]
    return {"size": [640, 360], "fps": 24, "duration": 2, "world": {"gradient": ["#31406b", "#e0a070"]},
            "materials": {"pedra": stone, "relva": {"base_color": "#3f5230", "roughness": 1},
                          "madeira": {"base_color": "#4a2f1d", "roughness": 0.8},
                          "telha": {"base_color": "#7a2e22", "roughness": 0.7}},
            "objects": objects, "lights": [{"type": "sun", "location": [-8, -6, 7], "energy": 3, "color": "#ffd2a0", "size": 3}],
            "camera": {"location": [9, -13, 4], "target": [0, 0, 2], "lens": 40, "preset": "orbit", "amount": 25}}


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="omni-motion-") as tmp:
        root = Path(tmp)
        for var, sub in (("XDG_CACHE_HOME", "cache"), ("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config"),
                         ("OMNIVISION_STUDIO_DIR", "studio")):
            os.environ[var] = str(root / sub)
        os.environ["OMNIVISION_ALLOWED_DIRS"] = tmp
        from omnivision import blender_scene as bs

        out: dict = {}

        def timed(label, fn, *a, **kw):
            start = time.monotonic()
            value = fn(*a, **kw)
            out[label] = {"seconds": round(time.monotonic() - start, 1),
                         "peak_child_rss_mb_so_far": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // 1024}
            return value

        args = {"data": DATA, "size": (540, 960), "fmt": "webm_alpha", "samples": 8}
        first = timed("vinheta", bs.motion_sequence, SCENES, **args)
        again = timed("vinheta_repetida", bs.motion_sequence, SCENES, **args)
        changed = [SCENES[0], SCENES[1], SCENES[2] | {"duration": 2.0}]
        partial = timed("vinheta_uma_cena_mudou", bs.motion_sequence, changed, **args)
        final = [o["text"] for o in bs.motion_spec("counter", DATA["preco"])["objects"] if o["name"] == "contador12"]

        scene = timed("medieval_cena", bs.create_blender_scene, medieval(), name="vila")
        reopened = bs.inspect_blend(scene["blend"])
        video = timed("medieval_render", bs.render_blender, scene["blend"], samples=8)
        glb = timed("medieval_glb", bs.export_scene, scene["blend"], "glb")
        ends = [subprocess.run(["ffmpeg", "-v", "error", "-i", video["output"], "-vf", f"select=eq(n\\,{n})",
                                "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                               check=True, capture_output=True).stdout for n in (0, 47)]
        motion = sum(abs(a - b) for a, b in zip(*ends)) / len(ends[0])

        checks = {
            "vinheta": first["frames"] == 135 and first["alpha"] and final == ["R$ 4,80"],
            "reuso": again["reused"] == [True] * 3 and partial["reused"] == [True, True, False] and partial["frames"] == 150,
            "medieval": video["frames"] == 48 and video["size"] == [640, 360] and video["fps"] == 24
            and not reopened["missing_files"] and bool(reopened["animation"]) and glb["reopened"]["meshes"] >= 7 and motion > 1,
        }
        out |= {"alpha_frames": first["checked"], "medieval_first_last_diff": round(motion, 2), "device": video["device"],
                "glb_reopened": glb["reopened"], "checks": checks}
        print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
