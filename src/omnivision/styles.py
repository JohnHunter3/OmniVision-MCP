"""Motor de referências: mede um vídeo de referência, guarda o estilo e o aplica em outra gravação.

Copia características (ritmo, cor, legenda, transições), nunca imagens, sons ou textos da referência.
"""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from .core import OmniError, content_id, report, safe_path
from .media import get_metadata
from .store import db, dumps
from .timeline import LOOKS, TRANSITIONS, layout, summary, validate

ASPECTS = ("pacing", "transitions", "zoom", "color", "captions", "audio")
# técnica detectada → transição equivalente do renderizador
EQUIVALENT = {"dissolucao": "dissolve", "wipe_ou_mascara": "wipe", "whip_pan": "whip", "whip_ou_desfoque": "whip",
              "passagem_pelo_preto": "fade", "fade_white": "flash"}


def analyze_reference(path: str, aspects: list[str] | None = None) -> dict:
    """Edição, cor, tipografia, som e música de um vídeo de referência, num relatório compacto."""
    from .color import analyze_color_grade
    from .editing import analyze_editing_style
    from .sound import analyze_sound_design
    from .typography import analyze_typography
    p = str(safe_path(path))
    meta = get_metadata(p)
    if meta["type"] != "video":
        raise OmniError("A referência precisa ser um vídeo.")
    wanted = aspects or ["editing", "color", "typography", "sound"]
    fns = {"editing": analyze_editing_style, "color": analyze_color_grade, "typography": analyze_typography,
           "sound": analyze_sound_design}
    if bad := set(wanted) - set(fns):
        raise OmniError(f"Aspectos desconhecidos: {', '.join(bad)}. Opções: {', '.join(fns)}")
    out: dict = {"path": p, "duration_s": meta["duration_s"], "resolution": [meta["video"]["width"], meta["video"]["height"]],
                 "fps": meta["video"].get("fps_avg")}
    for i, a in enumerate(wanted):
        report(i / len(wanted), a)
        try:
            out[a] = fns[a](p)
        except OmniError as exc:
            out[a] = {"available": False, "reason": str(exc)}
    return out


def extract_style(path: str, name: str = "") -> dict:
    """Transforma a análise da referência num estilo aplicável. name: também salva com esse nome."""
    st = _style_from(analyze_reference(path), name or Path(path).stem)
    if name:
        save_style(name, st)
    return st


def _style_from(r: dict, name: str) -> dict:
    e, c, t, s = r["editing"], r["color"], r["typography"], r["sound"]
    st: dict[str, Any] = {"name": name, "source": r["path"],
                          "format": {"width": r["resolution"][0], "height": r["resolution"][1], "fps": r["fps"]}}
    tech = e["techniques"]
    cuts = sum(tech.values()) or 1
    soft = {EQUIVALENT[k]: v for k, v in tech.items() if k in EQUIVALENT}
    p = e["pacing"]
    st["pacing"] = {"shot_median_s": p["shot_median_s"], "cuts_per_minute": p["cuts_per_minute"],
                    "class": "fast" if p["shot_median_s"] < 1.9 else "medium" if p["shot_median_s"] < 3.2 else "slow"}
    st["transitions"] = {"types": sorted(soft, key=lambda k: -soft[k]) or ["cut"], "ratio": round(sum(soft.values()) / cuts, 2)}
    scales = [x["evidence"]["escala"] for x in e["cuts"] if x["type"] == "punch_zoom"]
    st["zoom"] = {"punch_ratio": round(tech.get("punch_zoom", 0) / cuts, 2), "progressive_ratio": e["zoom"]["ratio"],
                  "amount": round(float(np.clip(np.median([abs(x - 1) if x > 1 else 1 / x - 1 for x in scales]) if scales
                                                else e["zoom"]["typical_amount"], 0, 0.4)), 3)}
    o = c["overall"]
    st["color"] = {"look": o["look"], "luminance": o["luminance_mean"], "contrast": o["contrast"], "saturation": o["saturation"],
                   "temperature_k": o["temperature_k"], "palette": [x.get("hex", x) if isinstance(x, dict) else x for x in c["palette"]]}
    if t.get("items"):
        m = t["summary"]
        body = [i for i in t["items"] if "color" in i]
        cap: dict[str, Any] = {"uppercase": m["uppercase_ratio"] > 0.6, "position": float(np.clip(m["vertical_position"], .1, .9)),
                               "density": "low" if m["chars_per_text"] < 15 else "normal" if m["chars_per_text"] < 28 else "high"}
        if m["main_colors"]:
            cap["color"] = m["main_colors"][0]
            accent = [x for x in m["main_colors"][1:] if _chroma(x) > 60]
            if accent:
                cap["accent"] = accent[0]
        if body:
            cap["size"] = round(float(np.clip(np.median([i["height_pct"] for i in body]) / 3.4, .6, 1.8)), 2)
            cap["bold"] = sum(i.get("weight") != "leve" for i in body) >= len(body) / 2
        st["captions"] = cap
    sync = e.get("music_sync") or {}
    st["audio"] = {"lufs": (s.get("loudness") or {}).get("integrated_lufs"), "sfx_per_minute":
                   round(sum(s.get("counts", {}).values()) * 60 / max(1, r["duration_s"]), 1), "music_sync": sync}
    st["note"] = "Estimado da imagem e do som finais; não são os parâmetros do projeto original."
    return st


def reference_profile(path: str, authorized: bool = False, name: str = "") -> dict:
    """Características mensuráveis de uma referência autorizada (ritmo, cortes, proporções, paleta, volume),
    com unidade, origem e confiança. Não guarda caminho, texto, trecho nem música. authorized: você tem permissão."""
    if authorized is not True:
        raise OmniError("Confirme que a referência pode ser estudada (authorized=true).")
    r = analyze_reference(path)
    st = _style_from(r, name or "referência")
    del st["source"]
    st.get("audio", {}).pop("music_sync", None)
    st["reference_id"] = content_id(Path(r["path"]))  # só para nunca usá-la como material
    p, shots = r["editing"]["pacing"], r["editing"]["shots"]
    lufs = st["audio"].get("lufs")
    if lufs is None or lufs < -60:
        lufs = None
        del st["audio"]
    w, h = r["resolution"]
    values = {"shot_median_s": (p["shot_median_s"], "s", "cortes detectados", .7),
              "shot_min_s": (p["shot_min_s"], "s", "cortes detectados", .7),
              "shot_max_s": (p["shot_max_s"], "s", "cortes detectados", .7),
              "cuts_per_minute": (p["cuts_per_minute"], "cortes/min", "cortes detectados", .7),
              "aspect_ratio": (round(w / h, 3), "largura/altura", "metadados", 1.0),
              "palette": (st["color"]["palette"], "hex", "quadros amostrados", .8),
              "lufs": (lufs, "LUFS", "áudio medido", .9)}
    st["measured"] = {k: {"value": v, "unit": u, "origin": o, "confidence": c} for k, (v, u, o, c) in values.items() if v is not None}
    st["missing"] = [k for k, v in values.items() if v[0] is None]
    st["evidence"] = [[round(s["start"], 2), round(s["end"], 2)] for s in shots[:40]]
    if name:
        save_style(name, st)
    return st


def _chroma(hex_: str) -> int:
    v = [int(hex_[i:i + 2], 16) for i in (1, 3, 5)]
    return max(v) - min(v)


# ---------------------------------------------------------------------------- biblioteca
def save_style(name: str, style: dict) -> dict:
    """Guarda um estilo; se já existir, cria nova versão e mantém a anterior no histórico."""
    if not name.strip() or not isinstance(style, dict) or not set(style) & set(ASPECTS):
        raise OmniError(f"Informe um nome e um estilo com ao menos um de: {', '.join(ASPECTS)}")
    style, now = style | {"name": name}, time.time()
    with db() as con:
        old = con.execute("SELECT * FROM styles WHERE name=?", (name,)).fetchone()
        if old:
            con.execute("INSERT INTO style_history VALUES(?,?,?,?)", (name, old["version"], old["data"], now))
            con.execute("UPDATE styles SET data=?, version=version+1, updated=? WHERE name=?", (dumps(style), now, name))
        else:
            con.execute("INSERT INTO styles VALUES(?,?,1,?,?)", (name, dumps(style), now, now))
    return {"name": name, "version": (old["version"] if old else 0) + 1}


def get_style(name: str) -> dict:
    with db() as con:
        r = con.execute("SELECT data FROM styles WHERE name=?", (name,)).fetchone()
    if not r:
        raise OmniError(f"Estilo não encontrado: {name}")
    return json.loads(r["data"])


def _resolve(style: str | dict) -> dict:
    return get_style(style) if isinstance(style, str) else style


def list_styles() -> list[dict]:
    with db() as con:
        rows = con.execute("SELECT * FROM styles ORDER BY updated DESC").fetchall()
    out = []
    for r in rows:
        s = json.loads(r["data"])
        out.append({"name": r["name"], "version": r["version"], "pacing": s.get("pacing", {}).get("class"),
                    "transitions": s.get("transitions", {}).get("types"), "look": s.get("color", {}).get("look"),
                    "updated": time.strftime("%Y-%m-%d", time.localtime(r["updated"]))})
    return out


def delete_style(name: str) -> dict:
    get_style(name)
    with db() as con:
        con.execute("DELETE FROM styles WHERE name=?", (name,))
        con.execute("DELETE FROM style_history WHERE name=?", (name,))
    return {"deleted": name}


def compare_styles(a: str | dict, b: str | dict) -> dict:
    """Diferenças entre dois estilos e uma semelhança de 0 a 1 por aspecto."""
    x, y = _resolve(a), _resolve(b)
    near = lambda u, v, scale: None if u is None or v is None else round(float(max(0, 1 - abs(u - v) / scale)), 2)
    g = lambda s, *k: s.get(k[0], {}).get(k[1])
    ta, tb = set(g(x, "transitions", "types") or []), set(g(y, "transitions", "types") or [])
    ca, cb = x.get("captions") or {}, y.get("captions") or {}
    keys = set(ca) & set(cb)
    sims = {"pacing": near(np.log2(max(.2, g(x, "pacing", "shot_median_s") or 1)), np.log2(max(.2, g(y, "pacing", "shot_median_s") or 1)), 2),
            "transitions": round(len(ta & tb) / max(1, len(ta | tb)), 2), "zoom": near(g(x, "zoom", "amount"), g(y, "zoom", "amount"), .25),
            "color": _mean([near(g(x, "color", k), g(y, "color", k), s) for k, s in
                            (("luminance", 40), ("contrast", 40), ("saturation", 30), ("temperature_k", 4000))]),
            "captions": round(sum(ca[k] == cb[k] for k in keys) / len(keys), 2) if keys else None}
    return {"similarity": sims, "overall": _mean(list(sims.values())),
            "differences": {k: [x.get(k), y.get(k)] for k in ("pacing", "transitions", "zoom", "color", "captions") if x.get(k) != y.get(k)}}


def _mean(v: list) -> float | None:
    v = [i for i in v if i is not None]
    return round(sum(v) / len(v), 2) if v else None


def merge_styles(a: str | dict, b: str | dict, weight: float = 0.5, take: dict[str, str] | None = None, name: str = "") -> dict:
    """Mistura dois estilos. weight: peso de b (0..1). take: {"color": "a", "captions": "b"} força a origem."""
    x, y, w = _resolve(a), _resolve(b), float(np.clip(weight, 0, 1))
    take = take or {}

    def mix(u, v):
        if u is None or v is None:
            return v if u is None else u
        if isinstance(u, dict) and isinstance(v, dict):
            return {k: mix(u.get(k), v.get(k)) for k in {**u, **v}}
        if isinstance(u, (int, float)) and isinstance(v, (int, float)) and not isinstance(u, bool) and not isinstance(v, bool):
            return round(u * (1 - w) + v * w, 3)
        return v if w > 0.5 else u

    out: dict = {k: copy.deepcopy(x.get(k) if take.get(k) == "a" else y.get(k) if take.get(k) == "b" else mix(x.get(k), y.get(k)))
                 for k in (*ASPECTS, "format")}
    out = {k: v for k, v in out.items() if v}
    if (s := out.get("pacing", {}).get("shot_median_s")):
        out["pacing"]["class"] = "fast" if s < 1.9 else "medium" if s < 3.2 else "slow"
    out["name"] = name or f"{x.get('name', 'a')} + {y.get('name', 'b')}"
    if name:
        save_style(name, out)
    return out


# ------------------------------------------------------------------------------ aplicação
def apply_style(timeline: dict, style: str | dict, aspects: list[str] | None = None, project: str = "",
                domain: str = "", match_reference_color: bool = False) -> dict:
    """Aplica um estilo a uma timeline existente. Preferências "evitar" do usuário vencem o estilo.
    match_reference_color: cria uma LUT por clipe principal a partir da referência (se o arquivo existir)."""
    from .director import _split_on_words, caption_preferences
    from .memory import get_profile, pref
    st, tl = _resolve(style), validate(copy.deepcopy(timeline))
    wanted, changes = aspects or list(ASPECTS), []
    if bad := set(wanted) - set(ASPECTS):
        raise OmniError(f"Aspectos desconhecidos: {', '.join(bad)}. Opções: {', '.join(ASPECTS)}")
    profile = get_profile(project, domain)
    avoid = pref(profile, "transition.avoid", [])
    if "pacing" in wanted and (shot := st.get("pacing", {}).get("shot_median_s")):
        before, clips = len(tl["video"]), []
        words = tl["captions"]["words"]
        for c, pos in zip(tl["video"], layout(tl)):
            start = pos["start"] / tl["fps"]
            local = [{"start": c["in"] + (w["start"] - start) * c["speed"], "end": c["in"] + (w["end"] - start) * c["speed"]}
                     for w in words if start <= w["start"] < start + pos["frames"] / tl["fps"]]
            if c["out"] - c["in"] <= shot * 1.6 or c.get("freeze"):
                clips.append(c)
                continue
            parts = _split_on_words(c, local, shot) if local else []
            if len(parts) < 2:
                n = max(1, round((c["out"] - c["in"]) / shot))
                e = np.linspace(c["in"], c["out"], n + 1)
                parts = [c | {"in": round(float(a), 4), "out": round(float(b), 4)} for a, b in zip(e, e[1:])]
            for k, part in enumerate(parts[1:]):
                part.pop("transition", None)
            clips += parts
        for i, c in enumerate(clips):
            c["id"] = f"c{i + 1}"
        tl["video"] = clips
        if len(clips) != before:
            changes.append(f"ritmo: {before} → {len(clips)} planos (alvo {shot:.1f} s)")
    if "zoom" in wanted and (z := st.get("zoom")) and z.get("amount", 0) > 0.01:
        n = 0
        for i in range(1, len(tl["video"])):
            a, b = tl["video"][i - 1], tl["video"][i]
            same = a["src"] == b["src"] and abs(a["out"] - b["in"]) < 1.0  # emenda do mesmo plano: disfarça com zoom
            if same and (a.get("zoom") or [1, 1])[1] < 1 + z["amount"] / 2:
                b["zoom"] = [1 + z["amount"]] * 2
                n += 1
            elif z.get("progressive_ratio", 0) > 0 and i % max(1, round(1 / z["progressive_ratio"])) == 0 and "zoom" not in b:
                b["zoom"] = [1.0, 1 + z["amount"]]
                n += 1
        changes.append(f"zoom de {z['amount']:.0%} em {n} planos")
    if "transitions" in wanted and (tr := st.get("transitions")):
        types = [t for t in tr["types"] if t in TRANSITIONS and t != "cut" and t not in avoid]
        every = round(1 / tr["ratio"]) if tr.get("ratio", 0) > 0.02 else 0
        n = 0
        for i, c in enumerate(tl["video"]):
            c.pop("transition", None)
            contiguous = i and tl["video"][i - 1]["src"] == c["src"] and abs(tl["video"][i - 1]["out"] - c["in"]) < 0.05
            if i and every and types and i % every == 0 and not contiguous and not tl["captions"]["words"]:
                c["transition"] = {"type": types[n % len(types)], "duration": 0.35}
                n += 1
        skipped = [t for t in tr["types"] if t in avoid]
        changes.append(f"{n} transições ({', '.join(types) or 'corte seco'})" + (f"; evitadas: {', '.join(skipped)}" if skipped else ""))
    if "color" in wanted and (co := st.get("color")):
        tl["look"] = {"preset": co["look"]} if co.get("look") in LOOKS else {}
        src = st.get("source")
        main = next((c["src"] for c in tl["video"] if not c["src"].startswith("color:")), None)
        if match_reference_color and src and main and Path(src).is_file():
            from .color import match_color
            m = match_color(main, src, 0.7)
            tl["look"] = {"lut": m["lut"]}
            changes.append(f"cor aproximada da referência (distância {m['distance_before']} → {m['distance_after']})")
        else:
            changes.append(f"cor: {co.get('look', 'natural')}")
    if "captions" in wanted and st.get("captions"):
        keep = {k: v for k, v in tl["captions"]["style"].items() if k in ("font", "style")}
        tl["captions"]["style"] = keep | st["captions"] | caption_preferences(profile)
        changes.append("legendas no estilo da referência")
    if "audio" in wanted and (l := st.get("audio", {}).get("lufs")):
        tl["mix"]["target_lufs"] = float(np.clip(l, -18, -11))
        changes.append(f"volume alvo {tl['mix']['target_lufs']:.0f} LUFS")
    tl["meta"]["style"] = st.get("name")
    tl = validate(tl)
    return {"timeline": tl, "changes": changes, "summary": summary(tl)}


def generate_edit_plan(style: str | dict, brief: dict | None = None) -> dict:
    """Instruções de edição legíveis para humanos e IA, a partir de um estilo."""
    s = _resolve(style)
    d = float((brief or {}).get("duration_s", 30))
    shot = s.get("pacing", {}).get("shot_median_s", 2.4)
    n = max(1, round(d / shot))
    tr, z, co, cap = s.get("transitions", {}), s.get("zoom", {}), s.get("color", {}), s.get("captions", {})
    soft = round(n * tr.get("ratio", 0))
    steps = [f"Montar cerca de {n} planos de {shot:.1f} s para {d:.0f} s de vídeo.",
             f"Usar corte seco na maioria; {soft} transições do tipo {', '.join(tr.get('types', ['cut']))}." if soft else "Usar apenas cortes secos.",
             f"Zoom de {z.get('amount', 0):.0%} em cerca de {round(n * max(z.get('punch_ratio', 0), z.get('progressive_ratio', 0)))} planos.",
             f"Cor: {co.get('look', 'natural')}; contraste {co.get('contrast', '-')}, saturação {co.get('saturation', '-')}."]
    if cap:
        steps.append(f"Texto {'em maiúsculas' if cap.get('uppercase') else 'em caixa normal'}, a {cap.get('position', .7):.0%} da altura, "
                     f"densidade {cap.get('density')}.")
    if a := s.get("audio", {}).get("lufs"):
        steps.append(f"Mixar a {a:.0f} LUFS; cerca de {s['audio'].get('sfx_per_minute', 0):.0f} efeitos por minuto.")
    return {"style": s.get("name"), "duration_s": d, "steps": steps, "parameters": {k: s[k] for k in ASPECTS if k in s}}
