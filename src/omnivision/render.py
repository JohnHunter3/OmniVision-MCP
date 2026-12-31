"""Renderização da timeline com FFmpeg, por trechos em cache.

Cada clipe (e cada transição) vira um trecho independente. Um trecho pronto é reutilizado, então
alterar um clipe refaz só ele, e uma interrupção retoma de onde parou com memória constante.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import numpy as np

from . import captions, host
from .core import (report, IMAGE_EXT, VIDEO_EXT, OmniError, config, content_id, current_job, digest, ffmpeg_input,
                   file_lock, heavy_slot, run, safe_output, tool)
from .media import get_metadata
from .perf import mode as perf_mode, require_ram, use_nvenc
from .timeline import TRANSITIONS, duration, layout, summary, validate

RATE = 48000
ENGINE = 4  # aumentar quando a imagem gerada mudar: invalida os trechos em cache
LOOKS = {"natural": "", "quente": "colortemperature=temperature=5200:mix=0.7,vibrance=intensity=0.12",
         "frio": "colortemperature=temperature=8200:mix=0.7,vibrance=intensity=0.08",
         "contrastado": "eq=contrast=1.14:saturation=1.12:gamma=0.98",
         "cinema": "curves=all='0/0.02 0.25/0.21 0.75/0.79 1/0.97',colorbalance=rs=-0.05:bs=0.07:rh=0.05:bh=-0.05,"
                   "eq=saturation=0.94",
         "pb": "hue=s=0,eq=contrast=1.08"}
VOICE_CHAIN = ("highpass=f=80,afftdn=nr=10:nf=-30,deesser=i=0.3,"
               "acompressor=threshold=0.09:ratio=3:attack=12:release=180:makeup=1.6")


def ffesc(value: str) -> str:
    """Escapa um valor (caminho) para uso dentro de um filtergraph."""
    v = str(value)
    if host.WINDOWS:  # o ffmpeg aceita "/" no Windows, e a barra invertida exigiria outra camada de escape
        v = v.replace("\\", "/")
    v = v.replace("\\", "\\\\").replace("'", "\\'").replace(":", "\\:")
    return re.sub(r"([\\'\[\],;])", r"\\\1", v)


# ----------------------------------------------------------------------------------- vídeo
def _inputs(c: dict, offset: int, n: int, fps: float) -> list[str]:
    """Entrada posicionada no quadro `offset` do clipe, com folga para o filtro de fps."""
    src = c["src"]
    span = n / fps * c["speed"] + 0.5
    if src.startswith("color:"):
        return ["-f", "lavfi", "-i", f"color=c=0x{src[7:]}:s=64x64:r={fps}:d={n / fps + 1:.3f}"]
    if Path(src).suffix.lower() in IMAGE_EXT:
        return ["-loop", "1", "-framerate", f"{fps}", "-t", f"{n / fps + 1:.3f}", *ffmpeg_input(Path(src))]
    start = c["in"] + offset / fps * c["speed"]
    if c.get("freeze"):
        start, span = c["in"], 1.0
    return [*(["-ss", f"{start:.6f}"] if start > 0 else []), "-t", f"{span:.4f}", *ffmpeg_input(Path(src))]


def _chain(c: dict, offset: int, total: int, w: int, h: int, fps: float, look: dict, label: str, out: str) -> str:
    """Filtros de um clipe: tempo, enquadramento, zoom animado e cor."""
    f = []
    if not c["src"].startswith("color:") and Path(c["src"]).suffix.lower() in VIDEO_EXT:
        meta = get_metadata(c["src"])["video"]
        if meta.get("dynamic_range") == "HDR":
            f.append("zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
                     "zscale=t=bt709:m=bt709:r=tv")
        if c.get("stabilize"):
            f.append("deshake=rx=32:ry=32:edge=mirror")
        f.append(f"setpts=(PTS-STARTPTS)/{c['speed']}")
    if c.get("freeze"):
        f.append("trim=end_frame=1,loop=loop=-1:size=1,setpts=N/FRAME_RATE/TB")
    f += [f"fps={fps}", "tpad=stop_mode=clone:stop_duration=5", "setsar=1"]
    fx, fy = c["focus"]
    if c["fit"] == "cover" or c["src"].startswith("color:"):
        z = "1"
        if "zoom" in c:
            a, b = c["zoom"]
            p = f"clip((n+{offset})/{max(1, total - 1)},0,1)"
            z = f"({a}+({b}-{a})*({p}*{p}*(3-2*{p})))"
        f.append(f"scale=w='{w}*{z}':h='{h}*{z}':force_original_aspect_ratio=increase:eval=frame:flags=bicubic")
        f.append(f"crop={w}:{h}:'(iw-ow)*{fx}':'(ih-oh)*{fy}'")
    elif c["fit"] == "contain":
        f += [f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic",
              f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black"]
    tail = [x for x in (LOOKS[look.get("preset", "natural")], _look_values(look),
                        f"lut3d=file={ffesc(look['lut'])}:interp=tetrahedral" if look.get("lut") else "") if x]
    tail += ["setsar=1", "format=yuv420p"]
    if c["fit"] == "blur" and not c["src"].startswith("color:"):
        a = f"{out}a"
        return (f"[{label}]{','.join(f)},split[{a}0][{a}1];[{a}0]scale={w // 4}:{h // 4}:"
                f"force_original_aspect_ratio=increase,crop={w // 4}:{h // 4},boxblur=12:2,eq=brightness=-0.12,scale={w}:{h}[{a}2];"
                f"[{a}1]scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic[{a}3];"
                f"[{a}2][{a}3]overlay=(W-w)/2:(H-h)/2,{','.join(tail)}[{out}]")
    return f"[{label}]{','.join(f + tail)}[{out}]"


def _look_values(look: dict) -> str:
    vals = {k: look[k] for k in ("brightness", "contrast", "saturation", "gamma") if k in look}
    return "eq=" + ":".join(f"{k}={float(v):.4f}" for k, v in vals.items()) if vals else ""


def _pieces(tl: dict) -> list[dict]:
    """Divide a trilha principal em corpos de clipe e transições, sem quadros repetidos ou perdidos."""
    out, lay = [], layout(tl)
    for i, (c, pos) in enumerate(zip(tl["video"], lay)):
        head = pos["overlap"]
        tail = lay[i + 1]["overlap"] if i + 1 < len(lay) else 0
        if head:
            prev = lay[i - 1]
            out.append({"kind": c["transition"]["type"], "a": i - 1, "a_off": prev["frames"] - head, "b": i,
                        "b_off": 0, "n": head})
        if (body := pos["frames"] - head - tail) > 0:
            out.append({"kind": "body", "b": i, "b_off": head, "n": body})
    return out


def _piece_cmd(tl: dict, p: dict, w: int, h: int, quality: str) -> list[str]:
    fps, lay = tl["fps"], layout(tl)
    if p["kind"] == "body":
        c = tl["video"][p["b"]]
        inputs = _inputs(c, p["b_off"], p["n"], fps)
        graph = _chain(c, p["b_off"], lay[p["b"]]["frames"], w, h, fps, tl["look"], "0:v:0", "v")
    else:
        a, b = tl["video"][p["a"]], tl["video"][p["b"]]
        inputs = _inputs(a, p["a_off"], p["n"], fps) + _inputs(b, 0, p["n"], fps)
        d = p["n"] / fps
        graph = ";".join([_chain(a, p["a_off"], lay[p["a"]]["frames"], w, h, fps, tl["look"], "0:v:0", "x"),
                          _chain(b, 0, lay[p["b"]]["frames"], w, h, fps, tl["look"], "1:v:0", "y"),
                          f"[x]trim=end_frame={p['n']},settb=1/{fps},setpts=N,fps={fps}[x1];[y]trim=end_frame={p['n']},settb=1/{fps},setpts=N,fps={fps}[y1]",
                          f"[x1][y1]xfade=transition={TRANSITIONS[p['kind']]}:duration={d:.6f}:offset=0,format=yuv420p[v]"])
    crf = "10" if quality == "final" else "20"
    return [tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *inputs, "-filter_complex", graph, "-map", "[v]", "-an",
            "-frames:v", str(p["n"]), "-r", f"{fps}", "-c:v", "libx264", "-preset", "ultrafast", "-crf", crf,
            "-bf", "0", "-pix_fmt", "yuv420p", "-video_track_timescale", str(round(fps * 1000)), "-threads",
            str(config().threads), "-f", "mp4"]


def _segments(tl: dict, w: int, h: int, quality: str, progress) -> tuple[list[Path], int]:
    root = config().cache_dir / "segments"
    root.mkdir(exist_ok=True, mode=0o700)
    pieces, files, reused = _pieces(tl), [], 0
    ids = {c["src"]: content_id(Path(c["src"])) for c in tl["video"] if not c["src"].startswith("color:")}
    if lut := tl["look"].get("lut"):
        ids[lut] = content_id(Path(lut))
    lay = layout(tl)
    for k, p in enumerate(pieces):
        current_job.get().check()
        clips = [{x: v for x, v in tl["video"][i].items() if x not in ("id", "note", "gain_db", "mute")}
                 for i in (p.get("a"), p["b"]) if i is not None]
        key = digest([ENGINE, {x: v for x, v in p.items() if x not in ("a", "b")}, clips,
                      [ids.get(c["src"]) for c in clips], [lay[i]["frames"] for i in (p.get("a"), p["b"]) if i is not None],
                      tl["look"], ids.get(lut), w, h, tl["fps"], quality])
        out = root / f"{key}.mp4"
        with file_lock(root / f"{key[:2]}.lock"):
            if out.is_file():
                os.utime(out)
                reused += 1
            else:
                part = out.with_suffix(".part")
                run([*_piece_cmd(tl, p, w, h, quality), str(part)])
                os.replace(part, out)
        files.append(out)
        progress((k + 1) / len(pieces), f"trecho {k + 1}/{len(pieces)}")
    return files, reused


# ----------------------------------------------------------------------------------- áudio
def _decode(src: str, start: float, length: float, chain: str = "", channels: int = 2) -> np.ndarray:
    r = run([tool("ffmpeg"), "-v", "error", "-nostdin", "-ss", f"{start:.6f}", "-t", f"{length:.6f}",
             *ffmpeg_input(Path(src)), "-map", "0:a:0", *(["-af", chain] if chain else []), "-ac", str(channels),
             "-ar", str(RATE), "-f", "f32le", "pipe:1"])
    return np.nan_to_num(np.frombuffer(r.stdout, np.float32).reshape(-1, channels).copy())


def _fade(y: np.ndarray, fade_in: float, fade_out: float) -> None:
    for sec, head in ((fade_in, True), (fade_out, False)):
        n = min(len(y), int(sec * RATE))
        if n > 1:
            ramp = np.sin(np.linspace(0, np.pi / 2, n, dtype=np.float32))[:, None]
            if head:
                y[:n] *= ramp
            else:
                y[-n:] *= ramp[::-1]


def _add(bus: np.ndarray, y: np.ndarray, at: float) -> None:
    i = round(at * RATE)
    n = min(len(y), len(bus) - i)
    if n > 0:
        bus[i:i + n] += y[:n]


def _duck_curve(voice: np.ndarray, duck_db: float) -> np.ndarray:
    """Ganho da música: desce quando há voz, com ataque rápido, retenção e retorno suave."""
    hop = RATE // 50
    mono = np.abs(voice).max(axis=1)
    n = len(mono) // hop + 1
    env = np.sqrt(np.pad(mono, (0, n * hop - len(mono))).reshape(n, hop).astype(np.float64) ** 2 @ np.ones(hop) / hop)
    active = env > max(10 ** (-45 / 20), env.max() * 10 ** (-28 / 20))
    hold, count = active.copy(), 0
    for i in range(n):
        count = 18 if active[i] else max(0, count - 1)
        hold[i] = count > 0
    hold[:-4] |= hold[4:]  # antecipa 80 ms para não cobrir a primeira sílaba
    gain, g = np.empty(n), 0.0
    for i in range(n):
        goal = duck_db if hold[i] else 0.0
        g += (goal - g) * (0.35 if goal < g else 0.06)
        gain[i] = g
    curve = np.interp(np.arange(len(mono)) / hop, np.arange(n), gain)
    return (10 ** (curve / 20)).astype(np.float32)[:, None]


def mix_audio(tl: dict, out: Path) -> dict:
    """Mixa voz, música e efeitos e normaliza ao alvo sem passar do pico verdadeiro."""
    total = round(duration(tl) * RATE)
    require_ram(int(total * 8 * 3 / 1e6) + 200, "Mixagem")
    mix, fps, lay = tl["mix"], tl["fps"], layout(tl)
    master = np.zeros((total, 2), np.float32)
    voiced = False
    chain = VOICE_CHAIN if mix["voice_enhance"] else ""
    for c, pos in zip(tl["video"], lay):
        if c["mute"] or c["src"].startswith("color:") or c.get("freeze") or Path(c["src"]).suffix.lower() in IMAGE_EXT:
            continue
        if not get_metadata(c["src"])["audio_tracks"]:
            continue
        tempo = [] if c["speed"] == 1 else [f"rubberband=tempo={c['speed']}"]
        y = _decode(c["src"], c["in"], pos["frames"] / fps * c["speed"], ",".join(([chain] if chain else []) + tempo))
        y = y[:round(pos["frames"] / fps * RATE)] * 10 ** (c["gain_db"] / 20)
        nxt = lay[tl["video"].index(c) + 1]["overlap"] if c is not tl["video"][-1] else 0
        _fade(y, max(pos["overlap"] / fps, 0.004), max(nxt / fps, 0.004))  # 4 ms evita estalo no corte
        _add(master, y, pos["start"] / fps)
        voiced = True
    others = []
    for c in tl["audio"]:
        room = total / RATE - c["at"]
        length = min(c["out"] - c["in"], room)
        y = _decode(c["src"], c["in"], length, chain if c["role"] == "voice" else "")
        if c["loop"] and len(y) and len(y) < room * RATE:
            y = np.tile(y, (int(np.ceil(room * RATE / len(y))), 1))[:round(room * RATE)]
        _fade(y, c["fade_in"], c["fade_out"])
        if auto := c.get("automation"):
            t = np.arange(len(y)) / RATE
            y *= (10 ** (np.interp(t, [a for a, _ in auto], [g for _, g in auto]) / 20)).astype(np.float32)[:, None]
        if c["pan"]:
            a = (c["pan"] + 1) * np.pi / 4
            y *= np.array([np.cos(a), np.sin(a)], np.float32) * np.sqrt(2)
        y *= 10 ** (c["gain_db"] / 20)
        if c["role"] == "voice":
            _add(master, y, c["at"])
            voiced = True
        else:
            others.append((c, y))
    curve = _duck_curve(master, mix["duck_db"]) if voiced and any(c["duck"] for c, _ in others) else None
    for c, y in others:
        if curve is not None and c["duck"]:
            i = round(c["at"] * RATE)
            seg = curve[i:i + len(y)]
            y[:len(seg)] *= seg
        _add(master, y, c["at"])
    del others
    raw = out.with_suffix(".f32")
    master.tofile(raw)
    silent = float(np.abs(master).max()) < 1e-5
    del master
    try:
        pcm = ["-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", str(raw)]
        bass = f"bass=g={mix['bass_db']}:f=90:w=0.7," if mix["bass_db"] else ""
        if silent:
            run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *pcm, "-c:a", "pcm_s24le", str(out)])
            return {"silent": True}
        gain, info, limit = 0.0, {}, mix["true_peak_db"] - 0.3
        for _ in range(3):  # o limitador reduz um pouco o volume: mede e compensa
            chain2 = (f"{bass}volume={gain:.2f}dB,aresample=192000,alimiter=limit={10 ** (limit / 20):.5f}:attack=3:"
                      f"release=80:level=disabled,aresample={RATE}")
            r = run([tool("ffmpeg"), "-hide_banner", "-nostats", "-nostdin", "-y", *pcm, "-af", chain2 +
                     ",loudnorm=print_format=json", "-f", "null", "-"])
            m = json.loads(re.findall(rb"\{[^{}]+\}", r.stderr)[-1])
            info = {"integrated_lufs": float(m["input_i"]), "true_peak_db": float(m["input_tp"])}
            delta = mix["target_lufs"] - info["integrated_lufs"]
            if abs(delta) < 0.4 or not np.isfinite(delta):
                break
            gain = float(np.clip(gain + delta, -30, 30))
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *pcm, "-af", chain2, "-ar", str(RATE), "-c:a", "pcm_s24le", str(out)])
        return {"silent": False, "gain_applied_db": round(gain, 2), **info}
    finally:
        raw.unlink(missing_ok=True)


# --------------------------------------------------------------------------------- montagem
def encoder(quality: str, name: str, force_cpu: bool = False) -> list[str]:
    m = perf_mode(name)
    if quality != "final":
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "25"]
    if not force_cpu and use_nvenc():
        return ["-c:v", "h264_nvenc", "-preset", m["nvenc"], "-rc", "vbr", "-cq", str(m["crf"] + 2), "-b:v", "0",
                "-spatial-aq", "1", "-profile:v", "high"]
    return ["-c:v", "libx264", "-preset", m["preset"], "-crf", str(m["crf"]), "-profile:v", "high"]


def render(tl: dict, out: str | Path, quality: str = "final", mode: str = "", progress=report,
           force_cpu: bool = False) -> dict:
    """Renderiza a timeline. quality: preview (reduzida) | final. As mídias de origem nunca são alteradas."""
    tl = validate(tl)
    if quality not in ("preview", "final"):
        raise OmniError("quality deve ser preview ou final.")
    out = safe_output(Path(out))
    if out.exists():
        raise OmniError(f"O arquivo já existe: {out.name}")
    w, h = tl["width"], tl["height"]
    if quality == "preview":
        k = min(1.0, perf_mode(mode)["preview_h"] / max(w, h))
        w, h = round(w * k / 2) * 2, round(h * k / 2) * 2
    total = sum(p["n"] for p in _pieces(tl))
    fps = tl["fps"]
    with heavy_slot(), tempfile.TemporaryDirectory(dir=config().cache_dir) as tmp:
        t = Path(tmp)
        files, reused = _segments(tl, w, h, quality, lambda f, s: progress(f * 0.6, s))
        progress(0.62, "áudio")
        audio = mix_audio(tl, t / "mix.wav")
        progress(0.75, "montagem")
        (t / "list.txt").write_text("".join(f"file '{f}'\n" for f in files), encoding="utf-8")
        inputs = ["-f", "concat", "-safe", "0", "-i", str(t / "list.txt"), "-i", str(t / "mix.wav")]
        graph, last = [], "0:v:0"
        for i, o in enumerate(tl["overlays"]):
            graph += _overlay(o, i, inputs, last, w, h, fps)
            last = f"o{i}"
        if tl["captions"]["words"] or tl["titles"]:
            (t / "legenda.ass").write_text(captions.to_ass(tl["captions"]["words"], tl["width"], tl["height"],
                                                           tl["captions"]["style"], tl["titles"]), encoding="utf-8")
            graph.append(f"[{last}]ass=filename={ffesc(str(t / 'legenda.ass'))}[t]")
            last = "t"
        graph.append(f"[{last}]format=yuv420p[vout]")
        part = out.with_name(f".{out.stem}.part{out.suffix}")

        def command(enc: list[str]) -> list[str]:
            return [tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *inputs, "-filter_complex", ";".join(graph),
                    "-map", "[vout]", "-map", "1:a:0", "-frames:v", str(total), "-r", f"{fps}", *enc,
                    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "aac",
                    "-b:a", "192k" if quality == "final" else "128k", "-t", f"{total / fps:.6f}", "-movflags",
                    "+faststart", str(part)]
        enc = encoder(quality, mode, force_cpu)
        try:
            try:
                run(command(enc))
            except OmniError:
                if "h264_nvenc" not in enc or current_job.get().cancel.is_set():
                    raise
                enc = encoder(quality, mode, force_cpu=True)  # GPU ocupada ou sem memória
                run(command(enc))
            os.replace(part, out)
        finally:
            part.unlink(missing_ok=True)
    progress(1.0, "pronto")
    return {"path": str(out), "quality": quality, **summary(tl), "render_resolution": f"{w}x{h}", "frames": total,
            "encoder": enc[1], "audio": audio, "segments": len(files), "segments_reused": reused,
            "size_mb": round(out.stat().st_size / 1e6, 2)}


def _overlay(o: dict, i: int, inputs: list[str], last: str, w: int, h: int, fps: float) -> list[str]:
    x, y, rw, rh = o["rect"]
    pw, ph = max(2, round(rw * w / 2) * 2), max(2, round(rh * h / 2) * 2)
    length, k = o["out"] - o["in"], sum(a == "-i" for a in inputs)
    if o["src"].startswith("color:"):
        inputs += ["-f", "lavfi", "-i", f"color=c=0x{o['src'][7:]}:s={pw}x{ph}:r={fps}:d={length:.4f}"]
    elif Path(o["src"]).suffix.lower() in IMAGE_EXT:
        inputs += ["-loop", "1", "-framerate", f"{fps}", "-t", f"{length:.4f}", *ffmpeg_input(Path(o["src"]))]
    else:
        inputs += ["-ss", f"{o['in']:.4f}", "-t", f"{length:.4f}", *ffmpeg_input(Path(o["src"]))]
    f = [f"fps={fps}", "format=rgba", f"scale={pw}:{ph}:force_original_aspect_ratio=increase", f"crop={pw}:{ph}"]
    if o["shape"] == "circle":
        f.append("geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*lte(hypot(X-W/2,Y-H/2),min(W,H)/2)'")
    if o["opacity"] < 1:
        f.append(f"colorchannelmixer=aa={o['opacity']}")
    if o["fade"]:
        f.append(f"fade=t=in:d={o['fade']}:alpha=1,fade=t=out:st={max(0, length - o['fade']):.4f}:d={o['fade']}:alpha=1")
    f.append(f"setpts=PTS-STARTPTS+{o['at']}/TB")
    return [f"[{k}:v:0]{','.join(f)}[p{i}]",
            f"[{last}][p{i}]overlay={round(x * w)}:{round(y * h)}:eof_action=pass:"
            f"enable='between(t,{o['at']:.4f},{o['at'] + length:.4f})'[o{i}]"]


def export_master(path: str, fmt: str = "prores") -> dict:
    """Converte uma entrega para outro formato: prores, h265, vp9, av1, gif, wav, mp3, flac."""
    from .audio import export_dir
    from .core import safe_path
    p = safe_path(path)
    table = {"prores": (".mov", ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le", "-c:a", "pcm_s24le"]),
             "h265": (".mp4", ["-c:v", "libx265", "-preset", "medium", "-crf", "22", "-tag:v", "hvc1", "-c:a", "aac", "-b:a", "192k"]),
             "vp9": (".webm", ["-c:v", "libvpx-vp9", "-crf", "31", "-b:v", "0", "-row-mt", "1", "-cpu-used", "3", "-c:a", "libopus", "-b:a", "160k"]),
             "av1": (".mkv", ["-c:v", "libsvtav1", "-preset", "8", "-crf", "32", "-c:a", "libopus", "-b:a", "160k"]),
             "gif": (".gif", ["-an", "-vf", "fps=12,scale='min(480,iw)':-2:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse"]),
             "wav": (".wav", ["-vn", "-c:a", "pcm_s24le"]), "mp3": (".mp3", ["-vn", "-c:a", "libmp3lame", "-q:a", "0"]),
             "flac": (".flac", ["-vn", "-c:a", "flac"])}
    if fmt not in table:
        raise OmniError(f"Formato deve ser um de: {', '.join(table)}")
    ext, args = table[fmt]
    out = safe_output(export_dir(p) / f"{p.stem}_{fmt}{ext}")
    with heavy_slot():
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *ffmpeg_input(p), *args, str(out)])
    meta = get_metadata(str(out))
    return {"path": str(out), "size_mb": round(out.stat().st_size / 1e6, 2), "duration_s": meta.get("duration_s"),
            "video": (meta.get("video") or {}).get("codec"), "audio": [a["codec"] for a in meta["audio_tracks"]]}


def copy_to(path: Path, target: Path) -> Path:
    shutil.copy2(path, target)
    return target
