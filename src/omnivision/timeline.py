"""Timeline universal versionada e conversões (OTIO, MLT, EDL, Blender VSE).

Formato (tempos em segundos; na renderização tudo vira quadros inteiros):

    {"schema": "omnivision.timeline", "version": 1, "fps": 30, "width": 1080, "height": 1920,
     "video":    [clipes em sequência: `src`, `in` e `out` (na mídia) ou `duration` (na tela), transição de entrada opcional],
     "overlays": [imagens/vídeos sobrepostos com `at`, `rect` e `opacity`],
     "audio":    [clipes de música, voz e efeitos com `at`, ganho, fades e automação],
     "titles":   [textos com `at` e `duration`],
     "captions": {"style": {...}, "words": [...]},
     "markers":  [{"t", "name"}], "look": {...}, "mix": {...}}
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .core import AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, OmniError, safe_path
from .media import get_metadata

SCHEMA, VERSION = "omnivision.timeline", 1
TRANSITIONS = {"cut": None, "dissolve": "fade", "fade": "fadeblack", "flash": "fadewhite", "slide": "slideleft",
               "whip": "hblur", "push": "smoothleft", "wipe": "wipeleft", "circle": "circleopen", "zoom": "zoomin",
               "glitch": "pixelize", "mask": "radial", "cover": "coverleft", "blinds": "hlwind"}
LOOKS = ("natural", "quente", "frio", "contrastado", "cinema", "pb")
FITS = ("cover", "contain", "blur")
ROLES = ("voice", "music", "sfx", "ambience")
FORMATS = {"reels": (1080, 1920), "stories": (1080, 1920), "tiktok": (1080, 1920), "shorts": (1080, 1920),
           "youtube": (1920, 1080), "institucional": (1920, 1080), "comercial": (1920, 1080),
           "anuncio": (1080, 1920), "feed": (1080, 1350), "quadrado": (1080, 1080)}


def _num(d: dict, key: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(d.get(key, default))
    except (TypeError, ValueError) as exc:
        raise OmniError(f"'{key}' deve ser número.") from exc
    if not math.isfinite(v) or not lo <= v <= hi:
        raise OmniError(f"'{key}'={v:g} fora do intervalo permitido [{lo:g}, {hi:g}].")
    return v


def _source(src: Any, kinds: set[str]) -> str:
    if isinstance(src, str) and src.startswith("color:"):
        import re
        if not re.fullmatch(r"color:#[0-9a-fA-F]{6}", src):
            raise OmniError(f"Cor inválida: {src}. Use color:#RRGGBB.")
        return src
    return str(safe_path(src or "", kinds))


def _span(c: dict, src: str) -> tuple[float, float]:
    """Entrada e saída válidas na mídia de origem."""
    if src.startswith("color:") or Path(src).suffix.lower() in IMAGE_EXT:
        return 0.0, _num(c, "duration", c.get("out", 3.0), 0.04, 3600)
    total = get_metadata(src).get("duration_s", 0.0)
    a = _num(c, "in", 0.0, 0, 1e6)
    if "duration" in c and "out" not in c:  # tempo na tela; a velocidade muda quanto da mídia é usado
        b = a + _num(c, "duration", 0, 0.04, 3600) * _num(c, "speed", 1, 0.1, 10)
    else:
        b = _num(c, "out", total, 0, 1e6)
        if "duration" in c and abs(b - a - float(c["duration"]) * float(c.get("speed", 1))) > 0.05:
            raise OmniError(f"{Path(src).name}: 'out' e 'duration' se contradizem; informe só um deles.")
    b = min(b, total)
    if b - a < 0.03:
        raise OmniError(f"Trecho vazio em {Path(src).name}: {a:.3f}–{b:.3f} s (duração {total:.3f} s).")
    return a, b


CLIP = {"id", "src", "in", "out", "duration"}
FIELDS = {"video": CLIP | {"speed", "gain_db", "mute", "fit", "focus", "zoom", "freeze", "stabilize", "note", "transition"},
          "overlays": CLIP | {"at", "rect", "opacity", "fade", "shape"},
          "audio": CLIP | {"role", "at", "gain_db", "fade_in", "fade_out", "pan", "loop", "duck", "automation"},
          "titles": {"text", "at", "duration", "style"}}


def _known_fields(tl: dict) -> None:
    for part, allowed in FIELDS.items():
        for i, c in enumerate(tl.get(part) or []):
            if not isinstance(c, dict):
                raise OmniError(f"{part}[{i}] deve ser um objeto.")
            if extra := set(c) - allowed:
                raise OmniError(f"Campos desconhecidos em {part}[{i}]: {', '.join(sorted(map(str, extra)))}. Aceitos: {', '.join(sorted(allowed))}")


def validate(tl: dict) -> dict:
    """Confere e normaliza. Erros dizem o que corrigir; campos desconhecidos são recusados."""
    if not isinstance(tl, dict) or tl.get("schema", SCHEMA) != SCHEMA:
        raise OmniError("Timeline inválida: schema desconhecido.")
    if tl.get("version", VERSION) > VERSION:
        raise OmniError("Timeline de uma versão mais nova do OmniVision.")
    known = {"schema", "version", "name", "fps", "width", "height", "video", "overlays", "audio", "titles",
             "captions", "markers", "look", "mix", "meta"}
    if extra := set(tl) - known:
        raise OmniError(f"Campos desconhecidos na timeline: {', '.join(sorted(extra))}")
    _known_fields(tl)
    out: dict = {"schema": SCHEMA, "version": VERSION, "name": str(tl.get("name", "sem nome"))[:120],
                 "fps": _num(tl, "fps", 30, 1, 120),
                 "width": int(_num(tl, "width", 1080, 64, 4096)) // 2 * 2,
                 "height": int(_num(tl, "height", 1920, 64, 4096)) // 2 * 2}
    fps = out["fps"]
    if not tl.get("video"):
        raise OmniError("A timeline precisa de ao menos um clipe em 'video'.")

    video = []
    for i, c in enumerate(tl["video"]):
        src = _source(c.get("src"), VIDEO_EXT | IMAGE_EXT)
        a, b = _span(c, src)
        n: dict = {"id": str(c.get("id", f"c{i + 1}")), "src": src, "in": round(a, 4), "out": round(b, 4),
                   "speed": _num(c, "speed", 1, 0.1, 10), "gain_db": _num(c, "gain_db", 0, -60, 24),
                   "mute": bool(c.get("mute", False)), "fit": c.get("fit", "cover")}
        if n["fit"] not in FITS:
            raise OmniError(f"fit deve ser {', '.join(FITS)}.")
        n["focus"] = [min(1.0, max(0.0, float(v))) for v in c.get("focus", [0.5, 0.5])][:2]
        if z := c.get("zoom"):
            n["zoom"] = [_num({"zoom": v}, "zoom", 1, 1, 4) for v in z][:2]
        if c.get("freeze"):
            n["freeze"] = True
        if c.get("stabilize"):
            n["stabilize"] = True
        if c.get("note"):
            n["note"] = str(c["note"])[:300]
        if (t := c.get("transition")) and i:
            kind = t.get("type", "dissolve") if isinstance(t, dict) else str(t)
            if kind not in TRANSITIONS:
                raise OmniError(f"Transição desconhecida: {kind}. Opções: {', '.join(TRANSITIONS)}")
            if kind != "cut":
                d = _num(t if isinstance(t, dict) else {}, "duration", 0.4, 0.05, 3)
                n["transition"] = {"type": kind, "duration": d}
        video.append(n)
    # a transição consome quadros dos dois lados: limita ao que existe
    lens = [frames(c, fps) for c in video]
    for i, c in enumerate(video):
        if "transition" in c:
            room = min(lens[i] - 1, lens[i - 1] - 1 - (round(video[i - 1].get("transition", {}).get("duration", 0) * fps)))
            d = min(round(c["transition"]["duration"] * fps), room)
            if d < 2:
                del c["transition"]
            else:
                c["transition"]["duration"] = round(d / fps, 4)
    out["video"] = video
    total = duration(out)

    out["overlays"] = []
    for i, c in enumerate(tl.get("overlays", [])):
        src = _source(c.get("src"), VIDEO_EXT | IMAGE_EXT)
        a, b = _span(c, src)
        rect = [float(v) for v in c.get("rect", [0, 0, 1, 1])]
        if len(rect) != 4 or not all(-1 <= v <= 2 for v in rect) or rect[2] <= 0 or rect[3] <= 0:
            raise OmniError("rect deve ser [x, y, largura, altura] em frações do quadro.")
        if c.get("shape", "rect") not in ("rect", "circle"):
            raise OmniError("shape deve ser rect ou circle.")
        out["overlays"].append({"id": str(c.get("id", f"o{i + 1}")), "src": src, "in": a, "out": b,
                                "at": _num(c, "at", 0, 0, max(total, 0.01)), "rect": rect,
                                "opacity": _num(c, "opacity", 1, 0, 1), "fade": _num(c, "fade", 0, 0, 5),
                                "shape": c.get("shape", "rect")})
    out["audio"] = []
    for i, c in enumerate(tl.get("audio", [])):
        src = _source(c.get("src"), AUDIO_EXT | VIDEO_EXT)
        a, b = _span(c, src)
        role = c.get("role", "music")
        if role not in ROLES:
            raise OmniError(f"role deve ser {', '.join(ROLES)}.")
        n = {"id": str(c.get("id", f"a{i + 1}")), "src": src, "in": a, "out": b, "role": role,
             "at": _num(c, "at", 0, 0, max(total, 0.01)), "gain_db": _num(c, "gain_db", 0, -60, 24),
             "fade_in": _num(c, "fade_in", 0, 0, 60), "fade_out": _num(c, "fade_out", 0, 0, 60),
             "pan": _num(c, "pan", 0, -1, 1), "loop": bool(c.get("loop", False)),
             "duck": bool(c.get("duck", role in ("music", "ambience")))}
        if c.get("automation"):
            n["automation"] = sorted([float(t), max(-60.0, min(24.0, float(g)))] for t, g in c["automation"])
        out["audio"].append(n)
    out["titles"] = []
    for c in tl.get("titles", []):
        if not str(c.get("text", "")).strip():
            raise OmniError("Título sem texto.")
        out["titles"].append({"text": str(c["text"])[:300], "at": _num(c, "at", 0, 0, max(total, 0.01)),
                              "duration": _num(c, "duration", 2, 0.1, 3600), "style": dict(c.get("style", {}))})
    cap = tl.get("captions") or {}
    words = []
    for w in cap.get("words", []):
        s, e = float(w["start"]), float(w["end"])
        if e > s and s < total:
            words.append({"w": str(w["w"]), "start": round(s, 3), "end": round(min(e, total), 3)})
    out["captions"] = {"style": dict(cap.get("style", {})), "words": sorted(words, key=lambda w: w["start"])}
    out["markers"] = [{"t": float(m["t"]), "name": str(m.get("name", ""))[:80]} for m in tl.get("markers", [])]
    look = dict(tl.get("look") or {})
    if look.get("preset", "natural") not in LOOKS:
        raise OmniError(f"look.preset deve ser {', '.join(LOOKS)}.")
    if look.get("lut"):
        look["lut"] = str(safe_path(look["lut"], {".cube"}))
    out["look"] = look
    mix = dict(tl.get("mix") or {})
    out["mix"] = {"target_lufs": _num(mix, "target_lufs", -14, -40, -5), "duck_db": _num(mix, "duck_db", -10, -40, 0),
                  "true_peak_db": _num(mix, "true_peak_db", -1, -9, 0),
                  "voice_enhance": bool(mix.get("voice_enhance", False)),
                  "bass_db": _num(mix, "bass_db", 0, -12, 12)}
    out["meta"] = dict(tl.get("meta") or {})
    return out


# ---------------------------------------------------------------------------------- posições
def frames(c: dict, fps: float) -> int:
    return max(1, round((c["out"] - c["in"]) / c.get("speed", 1) * fps))


def layout(tl: dict) -> list[dict]:
    """Quadro inicial, total e sobreposição de cada clipe da trilha principal."""
    fps, pos, out = tl["fps"], 0, []
    for c in tl["video"]:
        n = frames(c, fps)
        overlap = round(c.get("transition", {}).get("duration", 0) * fps)
        pos -= overlap
        out.append({"start": pos, "frames": n, "overlap": overlap})
        pos += n
    return out


def duration(tl: dict) -> float:
    last = layout(tl)[-1]
    return (last["start"] + last["frames"]) / tl["fps"]


def to_timeline_time(tl: dict, src: str, t: float) -> float | None:
    """Converte um instante da mídia de origem para a timeline (primeira ocorrência)."""
    for c, pos in zip(tl["video"], layout(tl)):
        if c["src"] == src and c["in"] - 1e-6 <= t <= c["out"] + 1e-6:
            return pos["start"] / tl["fps"] + (t - c["in"]) / c["speed"]
    return None


def fitted(tl: dict) -> dict:
    """Cópia para exportação: sons e sobreposições terminam junto com a montagem."""
    total, out = duration(tl), dict(tl)
    for k in ("audio", "overlays"):
        out[k] = [c | {"out": min(c["out"], c["in"] + total - c["at"])} for c in tl[k] if total - c["at"] > 0.04]
    return out


def summary(tl: dict) -> dict:
    kinds: dict[str, int] = {}
    for c in tl["video"][1:]:
        k = c.get("transition", {}).get("type", "cut")
        kinds[k] = kinds.get(k, 0) + 1
    return {"duration_s": round(duration(tl), 3), "resolution": f"{tl['width']}x{tl['height']}", "fps": tl["fps"],
            "clips": len(tl["video"]), "overlays": len(tl["overlays"]), "audio": len(tl["audio"]),
            "titles": len(tl["titles"]), "caption_words": len(tl["captions"]["words"]), "transitions": kinds}


# --------------------------------------------------------------------------------- conversões
def to_otio(tl: dict, target: Path) -> None:
    tl = fitted(tl)
    import opentimelineio as otio
    fps = tl["fps"]
    rt = lambda n: otio.opentime.RationalTime(n, fps)
    span = lambda a, n: otio.opentime.TimeRange(rt(a), rt(n))

    def ref(src: str):
        if src.startswith("color:"):
            return otio.schema.GeneratorReference(name=src, generator_kind="SolidColor", parameters={"color": src[6:]})
        is_image = Path(src).suffix.lower() in IMAGE_EXT
        total = None if is_image else span(0, round(get_metadata(src).get("duration_s", 0) * fps))
        return otio.schema.ExternalReference(target_url=Path(src).as_uri(), available_range=total)

    t = otio.schema.Timeline(name=tl["name"], global_start_time=rt(0))
    main = otio.schema.Track(name="V1", kind=otio.schema.TrackKind.Video)
    voice = otio.schema.Track(name="A1", kind=otio.schema.TrackKind.Audio)
    for c, pos in zip(tl["video"], layout(tl)):
        # em OTIO os clipes não se sobrepõem: a transição usa as sobras dos dois lados
        half_in = pos["overlap"] // 2
        nxt = tl["video"].index(c) + 1
        tail = layout(tl)[nxt]["overlap"] if nxt < len(tl["video"]) else 0
        n = pos["frames"] - half_in - (tail - tail // 2)
        begin = round(c["in"] * fps) + round(half_in * c["speed"])
        clip = otio.schema.Clip(name=Path(c["src"]).name if ":" not in c["src"][:6] else c["src"],
                                media_reference=ref(c["src"]), source_range=span(begin, n))
        if c["speed"] != 1:
            clip.effects.append(otio.schema.LinearTimeWarp(time_scalar=c["speed"]))
        clip.metadata["omnivision"] = {k: c[k] for k in ("fit", "focus", "zoom", "note") if k in c}
        if pos["overlap"]:
            main.append(otio.schema.Transition(name=c["transition"]["type"],
                                               transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
                                               in_offset=rt(half_in), out_offset=rt(pos["overlap"] - half_in)))
        main.append(clip)
        has_audio = (not c["mute"] and Path(c["src"]).suffix.lower() in VIDEO_EXT
                     and bool(get_metadata(c["src"])["audio_tracks"]))
        voice.append(otio.schema.Clip(name=clip.name, media_reference=ref(c["src"]), source_range=span(begin, n))
                     if has_audio else otio.schema.Gap(source_range=span(0, n)))
    t.tracks.append(main)
    for kind, items in (("Video", tl["overlays"]), ("Audio", tl["audio"])):
        lanes: list[tuple[Any, int]] = []
        for c in sorted(items, key=lambda c: c["at"]):
            at, n = round(c["at"] * fps), max(1, round((c["out"] - c["in"]) * fps))
            for k, (lane, end) in enumerate(lanes):
                if end <= at:
                    break
            else:
                lane, end, k = otio.schema.Track(name=f"{kind[0]}{len(lanes) + 2}", kind=kind), 0, len(lanes)
                lanes.append((lane, 0))
            if at > end:
                lane.append(otio.schema.Gap(source_range=span(0, at - end)))
            lane.append(otio.schema.Clip(name=Path(c["src"]).name, media_reference=ref(c["src"]),
                                         source_range=span(round(c["in"] * fps), n)))
            lanes[k] = (lane, at + n)
        if kind == "Audio":
            t.tracks.append(voice)
        for lane, _ in lanes:
            t.tracks.append(lane)
    for m in tl["markers"]:
        main.markers.append(otio.schema.Marker(name=m["name"], marked_range=span(round(m["t"] * fps), 1)))
    otio.adapters.write_to_file(t, str(target))


def from_otio(path: str) -> dict:
    """Importa a primeira trilha de vídeo de um .otio como cortes simples."""
    import opentimelineio as otio
    p = safe_path(path, {".otio"})
    try:
        t = otio.adapters.read_from_file(str(p))
        track = t.video_tracks()[0]
    except Exception as exc:
        raise OmniError(f"OTIO inválido: {type(exc).__name__}") from exc
    from urllib.parse import urlparse
    from urllib.request import url2pathname
    clips = []
    for c in track.find_clips():
        if not isinstance(c.media_reference, otio.schema.ExternalReference):
            continue
        r = c.trimmed_range()
        clips.append({"src": url2pathname(urlparse(c.media_reference.target_url).path),
                      "in": r.start_time.to_seconds(), "out": r.end_time_exclusive().to_seconds()})
    if not clips:
        raise OmniError("Nenhum clipe com mídia local no OTIO.")
    v = get_metadata(str(safe_path(clips[0]["src"])))["video"]
    return validate({"name": t.name or p.stem, "fps": round(track.duration().rate, 3), "width": v["width"],
                     "height": v["height"], "video": clips})


def to_edl(tl: dict, target: Path) -> None:
    from .integrations import _tc
    fps, lines = tl["fps"], [f"TITLE: {tl['name']}", "FCM: NON-DROP FRAME", ""]
    lay = layout(tl)
    for i, (c, pos) in enumerate(zip(tl["video"], lay), 1):
        # CMX 3600: os tempos de gravação não se sobrepõem; quem sai termina onde a dissolução começa
        tail = lay[i]["overlap"] if i < len(lay) else 0
        stop = c["out"] - tail / fps * c["speed"]
        rec, end = pos["start"] / fps, (pos["start"] + pos["frames"] - tail) / fps
        if pos["overlap"]:
            prev = tl["video"][i - 2]
            cut = _tc(prev["out"] - pos["overlap"] / fps * prev["speed"], fps)
            lines.append(f"{i:03d}  AX       V     C        {cut} {cut} {_tc(rec, fps)} {_tc(rec, fps)}")
        kind = f"D    {pos['overlap']:03d}" if pos["overlap"] else "C       "
        lines += [f"{i:03d}  AX       V     {kind} {_tc(c['in'], fps)} {_tc(stop, fps)} {_tc(rec, fps)} {_tc(end, fps)}",
                  f"* FROM CLIP NAME: {Path(c['src']).name}"]
        if c["speed"] != 1:
            lines.append(f"M2   AX       {fps * c['speed']:.1f}                {_tc(c['in'], fps)}")
        lines.append("")
    target.write_text("\n".join(lines), encoding="utf-8")


def to_mlt(tl: dict, target: Path) -> None:
    """MLT com transições luma, trilhas extras e volume. Abre no melt, Shotcut e Kdenlive."""
    tl = fitted(tl)
    import xml.etree.ElementTree as ET
    fps = tl["fps"]
    # sem LC_NUMERIC="C" o melt em pt_BR lê os decimais (geometria, ganho, velocidade) com vírgula
    root = ET.Element("mlt", title=tl["name"], producer="main", LC_NUMERIC="C")
    ET.SubElement(root, "profile", width=str(tl["width"]), height=str(tl["height"]),
                  frame_rate_num=str(round(fps * 1000)), frame_rate_den="1000", progressive="1",
                  sample_aspect_num="1", sample_aspect_den="1", display_aspect_num=str(tl["width"]),
                  display_aspect_den=str(tl["height"]))
    prop = lambda el, k, v: setattr(ET.SubElement(el, "property", name=k), "text", str(v))
    producers: dict[tuple, str] = {}

    def producer(src: str, speed: float = 1) -> str:
        key = (src, speed)
        if key not in producers:
            pid = producers[key] = f"p{len(producers)}"
            el = ET.SubElement(root, "producer", id=pid)
            if src.startswith("color:"):
                prop(el, "mlt_service", "color")
                prop(el, "resource", src[6:])
            elif speed != 1:
                prop(el, "mlt_service", "timewarp")
                prop(el, "resource", f"{speed}:{src}")
            else:
                prop(el, "resource", src)
            if Path(src).suffix.lower() in IMAGE_EXT or src.startswith("color:"):
                prop(el, "length", 10**6)
        return producers[key]

    def volume(entry, db: float) -> None:
        f = ET.SubElement(entry, "filter")
        prop(f, "mlt_service", "volume")
        prop(f, "level", db)

    ids = [producer(c["src"], c["speed"]) for c in tl["video"]]
    tail_ids = [producer(c["src"]) for c in tl["overlays"] + tl["audio"]]
    lay = layout(tl)
    # duas trilhas alternadas: a transição acontece onde os clipes se sobrepõem
    lanes = [ET.SubElement(root, "playlist", id=f"v{k}") for k in (0, 1)]
    ends = [0, 0]
    for i, (c, pos) in enumerate(zip(tl["video"], lay)):
        k = i % 2
        if pos["start"] > ends[k]:
            ET.SubElement(lanes[k], "blank", length=str(pos["start"] - ends[k]))
        a = round(c["in"] / c["speed"] * fps)
        e = ET.SubElement(lanes[k], "entry", producer=ids[i], out=str(a + pos["frames"] - 1))
        e.set("in", str(a))
        if c["mute"] or c["gain_db"]:
            volume(e, -100 if c["mute"] else c["gain_db"])
        ends[k] = pos["start"] + pos["frames"]
    extra = []
    for k, (c, pid) in enumerate(zip(tl["overlays"] + tl["audio"], tail_ids)):
        pl = ET.SubElement(root, "playlist", id=f"x{k}")
        extra.append((pl, c))
        if at := round(c["at"] * fps):
            ET.SubElement(pl, "blank", length=str(at))
        a = round(c["in"] * fps)
        e = ET.SubElement(pl, "entry", producer=pid, out=str(max(a, round(c["out"] * fps) - 1)))
        e.set("in", str(a))
        if "gain_db" in c:
            volume(e, c["gain_db"])
    tr = ET.SubElement(root, "tractor", id="main")
    for k in (0, 1):
        ET.SubElement(tr, "track", producer=f"v{k}")
    for k, (_pl, c) in enumerate(extra):
        t = ET.SubElement(tr, "track", producer=f"x{k}")
        t.set("hide", "video" if "role" in c else "audio")

    def transition(service: str, a: int, b: int, first: int, last: int, **props) -> None:
        t = ET.SubElement(tr, "transition")
        t.set("in", str(first))
        t.set("out", str(last))
        for key, v in {"a_track": a, "b_track": b, "mlt_service": service, **props}.items():
            prop(t, key, v)

    end = lay[-1]["start"] + lay[-1]["frames"] - 1
    for i, pos in enumerate(lay):
        stop = lay[i + 1]["start"] - 1 if i + 1 < len(lay) else end
        if i % 2:  # trilha de cima: visível enquanto o clipe dela é o atual
            transition("composite", 0, 1, pos["start"] + pos["overlap"], stop, geometry="0=0/0:100%x100%:100")
        if pos["overlap"]:
            transition("luma", 0, 1, pos["start"], pos["start"] + pos["overlap"] - 1, reverse=int(i % 2 == 0))
            transition("mix", 0, 1, pos["start"], pos["start"] + pos["overlap"] - 1, start=int(i % 2 == 0),
                       end=int(i % 2))
    transition("mix", 0, 1, 0, end, always_active=1, sum=1)
    for k, (_pl, c) in enumerate(extra, 2):
        if "role" in c:
            transition("mix", 0, k, 0, end, always_active=1, sum=1)
        else:
            x, y, w, h = (round(v * tl[side]) for v, side in zip(c["rect"], ("width", "height") * 2))
            a = round(c["at"] * fps)
            transition("composite", 0, k, a, a + round((c["out"] - c["in"]) * fps) - 1,
                       geometry=f"0={x}/{y}:{w}x{h}:{round(c['opacity'] * 100)}")
    ET.indent(root)
    ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)


def to_blender(tl: dict, target: Path) -> None:
    """Monta a timeline no VSE e salva um .blend editável; o script fica ao lado, com final .blend.py."""
    from .capabilities import blender_path
    from .core import heavy_slot, run
    script, exe = target.with_name(target.name + ".py"), blender_path()
    _blender_script(tl, script)
    if not exe:
        raise OmniError(f"Blender não encontrado; use o script {script} em outra máquina.")
    with heavy_slot():
        run([exe, "-b", "--factory-startup", "--python-exit-code", "3", "-P", str(script), "--", str(target)], timeout=180)
    if not target.is_file():
        raise OmniError("O Blender não gravou o arquivo .blend.")


def _blender_script(tl: dict, target: Path) -> None:
    tl = fitted(tl)
    rows = []
    for c, pos in zip(tl["video"], layout(tl)):
        kind = "color" if c["src"].startswith("color:") else \
            "image" if Path(c["src"]).suffix.lower() in IMAGE_EXT else "movie"
        rows.append({"kind": kind, "src": c["src"], "skip": round(c["in"] * tl["fps"]), "start": pos["start"] + 1,
                     "n": pos["frames"], "overlap": pos["overlap"], "speed": c["speed"], "fit": c["fit"],
                     "gain": round(10 ** (c["gain_db"] / 20), 4),
                     "sound": kind == "movie" and not c["mute"] and bool(get_metadata(c["src"])["audio_tracks"])})
    audio = [{"src": c["src"], "skip": round(c["in"] * tl["fps"]), "start": round(c["at"] * tl["fps"]) + 1,
              "n": max(1, round((c["out"] - c["in"]) * tl["fps"])), "gain": round(10 ** (c["gain_db"] / 20), 4),
              "pan": c["pan"]} for c in tl["audio"]]
    over = [{"kind": "color" if c["src"].startswith("color:") else "image" if Path(c["src"]).suffix.lower() in IMAGE_EXT else "movie",
             "src": c["src"], "skip": round(c["in"] * tl["fps"]), "start": round(c["at"] * tl["fps"]) + 1, "rect": c["rect"],
             "n": max(1, round((c["out"] - c["in"]) * tl["fps"])), "opacity": c["opacity"]} for c in tl["overlays"]]
    texts = [{"text": c["text"], "start": round(c["at"] * tl["fps"]) + 1, "n": max(1, round(c["duration"] * tl["fps"]))}
             for c in tl["titles"]]
    marks = [{"name": m["name"], "frame": round(m["t"] * tl["fps"]) + 1} for m in tl["markers"]]
    target.write_text(f'''# Gerado pelo OmniVision. Uso: blender -b --python ESTE_ARQUIVO -- saida.blend
import sys
import bpy

FPS, W, H = {tl["fps"]!r}, {tl["width"]}, {tl["height"]}
CLIPS = {rows!r}
AUDIO = {audio!r}
OVERLAYS = {over!r}
TEXTS = {texts!r}
MARKERS = {marks!r}

scene = bpy.context.scene
scene.view_settings.view_transform = "Standard"  # o padrão AgX mudaria as cores da mídia
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = W, H, 100
scene.render.fps, scene.render.fps_base = round(FPS), round(FPS) / FPS
seq = scene.sequence_editor or scene.sequence_editor_create()
strips = seq.strips
previous = None


def trim(s, c):
    s.frame_start = c["start"] - c["skip"]
    s.frame_final_start = c["start"]
    s.frame_final_end = c["start"] + c["n"]


for i, c in enumerate(CLIPS):
    channel = 3 + i % 2
    if c["kind"] == "color":
        s = strips.new_effect(name=f"clip{{i}}", type="COLOR", channel=channel, frame_start=c["start"], length=c["n"])
        s.color = [int(c["src"][7 + k:9 + k], 16) / 255 for k in (0, 2, 4)]
    elif c["kind"] == "image":
        s = strips.new_image(name=f"clip{{i}}", filepath=c["src"], channel=channel, frame_start=c["start"],
                             fit_method="FILL" if c["fit"] == "cover" else "FIT")
        s.frame_final_end = c["start"] + c["n"]
    else:
        s = strips.new_movie(name=f"clip{{i}}", filepath=c["src"], channel=channel, frame_start=c["start"],
                             fit_method="FILL" if c["fit"] == "cover" else "FIT")
        trim(s, c)
    if c["sound"]:
        a = strips.new_sound(name=f"voz{{i}}", filepath=c["src"], channel=1 + i % 2, frame_start=c["start"])
        trim(a, c)
        a.volume = c["gain"]
    if c["overlap"] and previous:
        strips.new_effect(name=f"transicao{{i}}", type="CROSS", channel=5, frame_start=c["start"],
                          length=c["overlap"], input1=previous, input2=s)
    if c["speed"] != 1:
        print("AVISO: ajuste a velocidade de", s.name, "para", c["speed"])
    previous = s
for i, c in enumerate(OVERLAYS):
    if c["kind"] == "color":
        s = strips.new_effect(name=f"sobreposicao{{i}}", type="COLOR", channel=6, frame_start=c["start"], length=c["n"])
        s.color = [int(c["src"][7 + k:9 + k], 16) / 255 for k in (0, 2, 4)]
    elif c["kind"] == "image":
        s = strips.new_image(name=f"sobreposicao{{i}}", filepath=c["src"], channel=6, frame_start=c["start"], fit_method="FILL")
        s.frame_final_end = c["start"] + c["n"]
    else:
        s = strips.new_movie(name=f"sobreposicao{{i}}", filepath=c["src"], channel=6, frame_start=c["start"], fit_method="FILL")
        trim(s, c)
    x, y, w, h = c["rect"]
    if c["kind"] == "color":
        s.transform.scale_x, s.transform.scale_y = w, h
    else:  # como no render: cobre o retângulo e corta o que sobra
        iw, ih = s.elements[0].orig_width, s.elements[0].orig_height
        k = max(w * W / iw, h * H / ih)
        s.transform.scale_x = s.transform.scale_y = k
        s.crop.min_x = s.crop.max_x = max(0, round((iw - w * W / k) / 2))
        s.crop.min_y = s.crop.max_y = max(0, round((ih - h * H / k) / 2))
    s.transform.offset_x, s.transform.offset_y = (x + w / 2 - 0.5) * W, (0.5 - y - h / 2) * H
    s.blend_alpha = c["opacity"]
for i, c in enumerate(AUDIO):
    a = strips.new_sound(name=f"audio{{i}}", filepath=c["src"], channel=8 + i, frame_start=c["start"])
    trim(a, c)
    a.volume, a.pan = c["gain"], c["pan"]
for i, c in enumerate(TEXTS):
    t = strips.new_effect(name=f"titulo{{i}}", type="TEXT", channel=7, frame_start=c["start"], length=c["n"])
    t.text, t.font_size = c["text"], H * 0.04
for m in MARKERS:
    scene.timeline_markers.new(m["name"], frame=m["frame"])
scene.frame_start, scene.frame_end = 1, max(1, CLIPS[-1]["start"] + CLIPS[-1]["n"] - 1)
if "--" in sys.argv:
    bpy.ops.wm.save_as_mainfile(filepath=sys.argv[sys.argv.index("--") + 1])
print("STRIPS", len(strips), "FIM", scene.frame_end)
''', encoding="utf-8")
