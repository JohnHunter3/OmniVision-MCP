"""Projeto nativo do Kdenlive (documento 1.1, Kdenlive 23.04 ou mais novo).

MLT puro (`timeline.to_mlt`) roda no melt, mas o Kdenlive não o reconhece como projeto: faltam o `main_bin`, a versão do
documento, a sequência e o trator do projeto. Estrutura conferida contra um projeto salvo pelo próprio Kdenlive.
"""

from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from .media import IMAGE_EXT, get_metadata
from .timeline import fitted, layout

SEQUENCE_ID, FIRST_CLIP_ID = 3, 4
BLACK = "color:#000000"
BLUR, DIM = 1.0, 0.8  # box_blur e não avfilter.gblur, que não lê decimais quando o sistema está em pt_BR


def _element(parent: ET.Element, tag: str, properties: dict, **attributes: object) -> ET.Element:
    el = ET.SubElement(parent, tag, {k: str(v) for k, v in attributes.items()})
    for name, value in properties.items():
        ET.SubElement(el, "property", name=name).text = str(value)
    return el


def to_kdenlive(tl: dict, target: Path) -> None:
    tl = fitted(tl)
    fps, lay = tl["fps"], layout(tl)
    total = lay[-1]["start"] + lay[-1]["frames"]
    seq = "{" + str(uuid.uuid4()) + "}"
    root = ET.Element("mlt", LC_NUMERIC="C", producer="main_bin", version="7.30.0")  # sem root="": o melt resolve caminhos relativos pela pasta do arquivo
    width, height = tl["width"], tl["height"]
    ET.SubElement(root, "profile", width=str(width), height=str(height), frame_rate_num=str(round(fps * 1000)),
                  frame_rate_den="1000", progressive="1", sample_aspect_num="1", sample_aspect_den="1",
                  display_aspect_num=str(width), display_aspect_den=str(height), colorspace="709",
                  description=f"{width}x{height} {fps:g} fps")
    _element(root, "producer", {"length": 2147483647, "eof": "continue", "resource": "black", "mlt_service": "color",
                                "kdenlive:playlistid": "black_track", "set.test_audio": 0},
             id="black_track", **{"in": 0, "out": total - 1})

    mixing = any(p["overlap"] for p in lay)
    bars = mixing and any(c["fit"] == "contain" for c in tl["video"])  # sem fundo próprio, o clipe anterior apareceria nas barras
    sources = [c["src"] for c in [*tl["video"], *tl["overlays"], *tl["audio"]]] + [BLACK] * bars
    ids = {src: FIRST_CLIP_ID + n for n, src in enumerate(dict.fromkeys(sources))}

    def facts(src: str) -> tuple[bool, bool, int]:
        """(tem imagem, tem som, duração em quadros)."""
        if src.startswith("color:") or Path(src).suffix.lower() in IMAGE_EXT:
            return True, False, total
        meta = get_metadata(src)
        return bool(meta.get("video")), bool(meta.get("audio_tracks")), max(1, round(meta.get("duration_s", 0) * fps))

    def untagged(src: str) -> bool:
        v = {} if Path(src).suffix.lower() in IMAGE_EXT else get_metadata(src).get("video") or {}
        return bool(v) and v.get("color_space") in (None, "", "unknown")

    info = {src: facts(src) for src in ids}
    made: list[str] = []

    def chain(src: str, speed: float = 1.0, only: str = "") -> str:
        """Um elemento por uso. `only` = "audio" | "video" nas trilhas; vazio no bin."""
        name, tag = f"chain{len(made)}", "chain"
        length = round(info[src][2] / speed)
        props: dict[str, object] = {"length": length, "eof": "pause", "kdenlive:id": ids[src], "kdenlive:folderid": -1,
                                    "kdenlive:clip_type": 0}
        if src.startswith("color:"):
            tag = "producer"
            props |= {"mlt_service": "color", "resource": src[6:], "kdenlive:clip_type": 2}
        elif Path(src).suffix.lower() in IMAGE_EXT:
            tag = "producer"
            props |= {"mlt_service": "qimage", "resource": src, "ttl": 25, "kdenlive:clip_type": 3}
        elif speed != 1:
            tag = "producer"
            props |= {"mlt_service": "timewarp", "resource": f"{speed}:{src}", "warp_speed": speed, "warp_resource": src}
        else:
            props |= {"mlt_service": "avformat-novalidate", "resource": src, "seekable": 1}
        if not src.startswith("color:") and untagged(src):
            props["force_colorspace"] = 601  # sem etiqueta de cor, o render lê 601 e o MLT suporia 709 em HD
        if only:
            props |= {"set.test_audio": int(only == "video"), "set.test_image": int(only == "audio")}
        made.append(name)
        _element(root, tag, props, id=name, out=length - 1)
        return name

    bin_chains = {src: chain(src) for src in ids}

    def level(db: float) -> dict:
        return {"mlt_service": "volume", "kdenlive_id": "volume", "level": db}

    # cada trilha: lista de (início, chain, entrada, saída, id do clipe, filtros)
    main_video: list[list[tuple]] = [[], []]
    main_audio: list[list[tuple]] = [[], []]
    backdrop: list[list[tuple]] = [[], []]  # fundo desfocado (blur) ou preto (contain) logo abaixo de cada trilha principal

    def filled(c: dict, focus: list[float]) -> tuple[int, int, int, int] | None:
        """Retângulo que preenche o quadro como o render (fit="cover"). None quando a proporção já é a mesma."""
        v = {} if c["src"].startswith("color:") else get_metadata(c["src"]).get("video") or {}
        if not v.get("width") or not v.get("height"):
            return None
        scale = max(width / v["width"], height / v["height"])
        w, h = round(v["width"] * scale), round(v["height"] * scale)
        if abs(w - width) <= 1 and abs(h - height) <= 1:
            return None
        return round((width - w) * focus[0]), round((height - h) * focus[1]), w, h

    def placed(rect: tuple[int, int, int, int] | None, first: int, last: int, fade_in: int, fade_out: int) -> list[dict]:
        """Transformação do clipe; a dissolução é a opacidade da trilha de cima subindo ou descendo."""
        if not rect and not fade_in and not fade_out:
            return []
        box = " ".join(map(str, rect or (0, 0, width, height)))
        keys = f"{box} 1"
        if fade_in or fade_out:
            n = last - first
            points = ({0: 0, fade_in: 1} if fade_in else {0: 1}) | ({n - fade_out + 1: 1, n + 1: 0} if fade_out else {})
            keys = ";".join(f"{k}={box} {v}" for k, v in sorted(points.items()))
        return [{"mlt_service": "qtblend", "kdenlive_id": "qtblend", "compositing": 0, "distort": 0, "rect": keys, "in": first, "out": last}]

    for i, (c, pos) in enumerate(zip(tl["video"], lay)):
        k = i % 2 if mixing else 0  # sem transição, uma trilha só
        src = c["src"]
        first = round(c["in"] / c["speed"] * fps)
        last = first + pos["frames"] - 1
        if info[src][0]:
            tail = lay[i + 1]["overlap"] if i + 1 < len(lay) else 0
            fade = (pos["overlap"], tail) if k == 1 else (0, 0)  # só a trilha de cima precisa mudar de opacidade
            main_video[k].append((pos["start"], chain(src, c["speed"], "video"), first, last, ids[src],
                                  placed(filled(c, c["focus"]) if c["fit"] == "cover" else None, first, last, *fade)))
            if c["fit"] == "blur" and (behind := filled(c, [0.5, 0.5])):
                # o render desfoca 48 px do quadro final; aqui o filtro age na mídia, em % (100 = 10% da largura dela)
                soft = round(BLUR * 48 / behind[2] * 1000)
                backdrop[k].append((pos["start"], chain(src, c["speed"], "video"), first, last, ids[src],
                                    [{"mlt_service": "box_blur", "kdenlive_id": "box_blur", "hradius": soft, "vradius": soft},
                                     *placed(behind, first, last, *fade),
                                     {"mlt_service": "brightness", "kdenlive_id": "brightness", "level": DIM}]))
            elif c["fit"] == "contain" and bars:
                size = pos["frames"] - 1
                backdrop[k].append((pos["start"], chain(BLACK, 1.0, "video"), 0, size, ids[BLACK], placed(None, 0, size, *fade)))
        if info[src][1] and not c["mute"]:
            filters = [level(c["gain_db"])] if c["gain_db"] else []
            if pos["overlap"]:
                filters.append({"mlt_service": "volume", "kdenlive_id": "fadein", "gain": 0, "end": 1,
                                "in": first, "out": first + pos["overlap"] - 1})
            if i + 1 < len(lay) and lay[i + 1]["overlap"]:
                filters.append({"mlt_service": "volume", "kdenlive_id": "fadeout", "gain": 1, "end": 0,
                                "in": last - lay[i + 1]["overlap"] + 1, "out": last})
            main_audio[k].append((pos["start"], chain(src, c["speed"], "audio"), first, last, ids[src], filters))

    def lanes(items: list[dict], kind: str) -> list[list[tuple]]:
        """Distribui camadas e sons em trilhas sem sobreposição."""
        out: list[list[tuple]] = []
        ends: list[int] = []
        for c in items:
            at, first = round(c["at"] * fps), round(c["in"] * fps)
            last = max(first, round(c["out"] * fps) - 1)
            filters = []
            if kind == "audio" and c.get("gain_db"):
                filters.append(level(c["gain_db"]))
            if kind == "video":
                x, y, w, h = (round(v * (width if n % 2 == 0 else height)) for n, v in enumerate(c["rect"]))
                filters.append({"mlt_service": "qtblend", "kdenlive_id": "qtblend", "compositing": 0, "distort": 0,
                                "rect": f"{x} {y} {w} {h} {c['opacity']:g}"})
            n = next((n for n, end in enumerate(ends) if at >= end), len(out))
            if n == len(out):
                out.append([])
                ends.append(0)
            out[n].append((at, chain(c["src"], 1.0, kind), first, last, ids[c["src"]], filters))
            ends[n] = at + last - first + 1
        return out

    sounds = lanes([c for c in tl["audio"] if info[c["src"]][1]], "audio")
    layers = lanes([c for c in tl["overlays"] if info[c["src"]][0]], "video")
    audio_tracks = sounds + [t for t in main_audio[::-1] if t] or [[]]
    main_tracks = [t for k in (0, 1) for t in (backdrop[k], main_video[k]) if t]
    video_tracks = [*main_tracks, *layers]
    tracks = [("audio", t) for t in audio_tracks] + [("video", t) for t in video_tracks]

    for n, (kind, entries) in enumerate(tracks):
        flag = {"kdenlive:audio_track": 1} if kind == "audio" else {}
        first_list = _element(root, "playlist", flag, id=f"playlist{2 * n}")
        _element(root, "playlist", flag, id=f"playlist{2 * n + 1}")
        cursor = 0
        for start, name, first, last, clip_id, filters in entries:
            if start > cursor:
                ET.SubElement(first_list, "blank", length=str(start - cursor))
            entry = _element(first_list, "entry", {"kdenlive:id": clip_id}, producer=name, **{"in": first, "out": last})
            for f in filters:
                span = {k: f[k] for k in ("in", "out") if k in f}
                _element(entry, "filter", {k: v for k, v in f.items() if k not in span}, **span)
            cursor = start + last - first + 1
        tractor = _element(root, "tractor", flag | {"kdenlive:timeline_active": 1, "kdenlive:trackheight": 67,
                                                    "kdenlive:collapsed": 0}, id=f"tractor{n}", **{"in": 0})
        for k in (0, 1):
            ET.SubElement(tractor, "track", hide="video" if kind == "audio" else "audio", producer=f"playlist{2 * n + k}")

    n_audio = len(audio_tracks)
    sequence = _element(root, "tractor", {
        "kdenlive:uuid": seq, "kdenlive:clipname": "Sequence 1", "kdenlive:producer_type": 17, "kdenlive:id": SEQUENCE_ID,
        "kdenlive:clip_type": 0, "kdenlive:duration": total, "kdenlive:maxduration": total, "kdenlive:folderid": 2,
        "kdenlive:sequenceproperties.documentuuid": seq, "kdenlive:sequenceproperties.hasAudio": 1,
        "kdenlive:sequenceproperties.hasVideo": 1, "kdenlive:sequenceproperties.tracksCount": len(tracks),
        "kdenlive:sequenceproperties.activeTrack": n_audio, "kdenlive:sequenceproperties.videoTarget": n_audio,
        "kdenlive:sequenceproperties.audioTarget": n_audio - 1}, id=seq, **{"in": 0, "out": total - 1})
    ET.SubElement(sequence, "track", producer="black_track")
    for n in range(len(tracks)):
        ET.SubElement(sequence, "track", producer=f"tractor{n}")
    for n, (kind, _) in enumerate(tracks, 1):
        common = {"a_track": 0, "b_track": n, "internal_added": 237, "always_active": 1}
        if kind == "audio":
            extra = {"mlt_service": "mix", "kdenlive_id": "mix", "accepts_blanks": 1, "sum": 1}
        else:
            extra = {"mlt_service": "qtblend", "compositing": 0, "distort": 0, "rotate_center": 0}
        _element(sequence, "transition", common | extra)

    bin_list = _element(root, "playlist", {
        "kdenlive:folder.-1.2": "Sequences", "kdenlive:docproperties.version": "1.1", "kdenlive:docproperties.uuid": seq,
        "kdenlive:docproperties.activetimeline": seq, "kdenlive:docproperties.opensequences": seq,
        "kdenlive:docproperties.audioChannels": 2, "kdenlive:docproperties.documentid": uuid.uuid4().int % 10**13,
        "kdenlive:docproperties.enableproxy": 0, "kdenlive:docproperties.profile": f"{width}x{height}_{fps:g}",
        "xml_retain": 1}, id="main_bin")  # sem "profile" o Kdenlive não lê o <profile> e acusa perfil corrompido
    for src, name in bin_chains.items():
        ET.SubElement(bin_list, "entry", {"producer": name, "in": "0", "out": str(info[src][2] - 1)})
    ET.SubElement(bin_list, "entry", {"producer": seq, "in": "0", "out": str(total - 1)})
    project = _element(root, "tractor", {"kdenlive:projectTractor": 1}, id="project", **{"in": 0, "out": total - 1})
    ET.SubElement(project, "track", {"producer": seq, "in": "0", "out": str(total - 1)})
    ET.indent(root)
    ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)
