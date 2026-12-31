"""Metadados (ffprobe), decodificação e extração de quadros com PTS reais."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

from . import host
from .core import AUDIO_EXT, IMAGE_EXT, OmniError, cached, content_id, current_job, ffmpeg_input, run, safe_path, tool

PTS_RE = re.compile(rb"Parsed_showinfo.*?\bn:\s*\d+.*?\bpts_time:\s*(-?[\d.]+)")


def fmt_time(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def parse_time(value: str | float | int | None) -> float | None:
    """Aceita segundos, MM:SS ou HH:MM:SS(.mmm)."""
    if value is None or value == "":
        return None
    try:
        parts = [float(p) for p in str(value).replace(",", ".").split(":")]
    except ValueError as exc:
        raise OmniError(f"Tempo inválido: {value}") from exc
    signed = any(x.strip().startswith("-") for x in str(value).split(":"))  # "-00:10" viraria 10 s
    if len(parts) > 3 or signed or not all(np.isfinite(parts)):
        raise OmniError(f"Tempo inválido: {value}")
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


def _rate(value: str | None) -> float | None:
    try:
        f = float(Fraction(value or "0"))
        return round(f, 3) if f else None
    except (ValueError, ZeroDivisionError):
        return None


def _num(value, cast=float):
    try:
        return cast(value)
    except (TypeError, ValueError):
        return None


def _probe(path: Path) -> dict:
    r = run([tool("ffprobe"), "-v", "error", "-protocol_whitelist", "file,pipe,crypto,data",
             "-print_format", "json", "-show_format", "-show_streams", "-show_chapters", str(path)],
            timeout=120, check=False)
    data = json.loads(r.stdout or b"{}")
    if r.returncode != 0 or not data.get("streams"):
        msg = r.stderr.decode(errors="replace").strip().splitlines()[-1:] or ["sem streams"]
        raise OmniError(f"Arquivo corrompido ou não reconhecido: {path.name} ({msg[0]})")
    return data


def _vfr(path: Path) -> dict | None:
    """Mede o intervalo entre PTS de pacotes (sem decodificar)."""
    r = run([tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+120",
             "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)], timeout=120, check=False)
    pts = sorted(t for t in (_num(x.strip(b",")) for x in r.stdout.split()) if t is not None)
    d = np.diff(pts)
    d = d[d > 1e-4]
    if len(d) < 3:
        return None
    med = float(np.median(d))
    irregular = float(np.mean(np.abs(d - med) > max(0.0015, med * 0.05)))
    return {"variable": irregular > 0.01, "min_interval_ms": round(float(d.min()) * 1000, 2),
            "max_interval_ms": round(float(d.max()) * 1000, 2), "frames_sampled": len(d) + 1}


def _decode_check(path: Path, full: bool) -> dict:
    """Decodifica o arquivo (inteiro em modo forense; senão início e fim) e conta erros."""
    errors: list[str] = []
    windows = [[]] if full else [["-t", "3"], ["-sseof", "-3"]]
    for window in windows:
        r = run([tool("ffmpeg"), "-v", "error", "-nostdin", "-xerror", *window, *ffmpeg_input(path),
                 "-f", "null", "-"], check=False)
        errors += r.stderr.decode(errors="replace").strip().splitlines()
        if r.returncode != 0 and not errors:
            errors.append(f"ffmpeg retornou {r.returncode}")
    return {"checked": "completo" if full else "início e fim (3 s)", "ok": not errors,
            "errors": errors[:8]}


def get_metadata(path: str, full_check: bool = False) -> dict:
    p = safe_path(path)

    def compute(_art: Path) -> dict:
        data = _probe(p)
        fmt, streams = data["format"], data["streams"]
        video = [s for s in streams if s["codec_type"] == "video"
                 and not s.get("disposition", {}).get("attached_pic")]
        audio = [s for s in streams if s["codec_type"] == "audio"]
        subs = [s for s in streams if s["codec_type"] == "subtitle"]
        is_image = p.suffix.lower() in IMAGE_EXT and p.suffix.lower() != ".gif"
        meta: dict = {"file": p.name, "extension": p.suffix.lower().lstrip("."),
                      "container": fmt.get("format_name"), "size_bytes": int(fmt.get("size", 0)),
                      "content_id": content_id(p),
                      "type": "image" if is_image else "video" if video else "audio" if audio else
                      "subtitle"}
        duration = _num(fmt.get("duration"))
        if duration is not None and not is_image:
            meta["duration_s"] = round(duration, 3)
        if start := _num(fmt.get("start_time")):
            meta["start_time_s"] = start
        if br := _num(fmt.get("bit_rate"), int):
            meta["bitrate_bps"] = br
        if video:
            v = video[0]
            rot = 0
            for side in v.get("side_data_list", []):
                if "rotation" in side:
                    rot = int(side["rotation"]) % 360
            w, h = v.get("width"), v.get("height")
            dw, dh = (h, w) if rot in (90, 270) else (w, h)
            sar = v.get("sample_aspect_ratio")
            dar = v.get("display_aspect_ratio")
            if not dar or dar == "0:1":
                ratio = Fraction(dw, dh) if dw and dh else None
                dar = f"{ratio.numerator}:{ratio.denominator}" if ratio else None
            elif rot in (90, 270):
                dar = ":".join(reversed(dar.split(":")))
            trc = v.get("color_transfer")
            info = {
                "codec": v.get("codec_name"), "profile": v.get("profile"), "width": dw, "height": dh,
                "coded_resolution": f"{w}x{h}", "rotation": rot, "aspect_ratio": dar,
                "sample_aspect_ratio": sar,
                "orientation": "vertical" if dh > dw else "horizontal" if dw > dh else "quadrado",
                "fps_avg": _rate(v.get("avg_frame_rate")), "fps_nominal": _rate(v.get("r_frame_rate")),
                "pix_fmt": v.get("pix_fmt"), "bit_depth": _num(v.get("bits_per_raw_sample"), int),
                "color_space": v.get("color_space"), "color_primaries": v.get("color_primaries"),
                "color_transfer": trc, "color_range": v.get("color_range"),
                "dynamic_range": "HDR" if trc in ("smpte2084", "arib-std-b67") else "SDR",
                "bitrate_bps": _num(v.get("bit_rate"), int), "frames": _num(v.get("nb_frames"), int),
            }
            if info["bit_depth"] is None and (m := re.search(r"p(10|12)", info["pix_fmt"] or "")):
                info["bit_depth"] = int(m.group(1))
            if not is_image and (vfr := _vfr(p)):
                info["frame_timing"] = vfr
            meta["video"] = {k: v for k, v in info.items() if v is not None}
        meta["audio_tracks"] = [{k: v for k, v in {
            "index": s["index"], "codec": s.get("codec_name"), "profile": s.get("profile"),
            "sample_rate": _num(s.get("sample_rate"), int), "channels": s.get("channels"),
            "layout": s.get("channel_layout"), "bitrate_bps": _num(s.get("bit_rate"), int),
            "duration_s": _num(s.get("duration")), "language": s.get("tags", {}).get("language"),
        }.items() if v is not None} for s in audio]
        meta["subtitle_tracks"] = [{"index": s["index"], "codec": s.get("codec_name"),
                                    "language": s.get("tags", {}).get("language")} for s in subs]
        tags = {k.lower(): v for k, v in fmt.get("tags", {}).items()}
        if created := tags.get("creation_time"):
            meta["created"] = created
        device = {k: v for k, v in tags.items() if any(x in k for x in
                  ("make", "model", "encoder", "device", "com.android", "software"))}
        if device:
            meta["device_tags"] = device
        meta["integrity"] = _decode_check(p, full_check)
        return meta

    return cached(p, "metadata", {"full": full_check}, compute)[0]


def duration_of(path: Path) -> float:
    meta = get_metadata(str(path))
    return float(meta.get("duration_s") or 0.0)


# ------------------------------------------------------------------------ decodificação
def iter_frames(path: Path, width: int = 192, start: float = 0.0, end: float | None = None,
                fps: float | None = None, every: float | None = None):
    """Gera (tempo_s, quadro BGR) reduzidos, com o PTS real de apresentação."""
    meta = get_metadata(str(path))
    v = meta.get("video")
    if not v:
        raise OmniError("Arquivo sem trilha de vídeo.")
    offset = meta.get("start_time_s", 0.0)
    w = min(width, v["width"]) // 2 * 2
    h = max(2, int(round(v["height"] * w / v["width"] / 2)) * 2)
    seek = ["-ss", f"{start:.3f}"] if start > 0 else []
    limit = ["-to", f"{end + offset:.3f}"] if end is not None else []
    chain = ([f"fps={fps}"] if fps else []) + \
        ([f"select='isnan(prev_selected_t)+gte(t-prev_selected_t\\,{every:.4f})'"] if every else []) + \
        [f"scale={w}:{h}", "showinfo"]
    # log lido por outra abertura do arquivo: cada uma tem a sua posição, e o ffmpeg segue escrevendo na dele
    with tempfile.TemporaryDirectory() as tmp, open(Path(tmp) / "log", "wb") as err, open(Path(tmp) / "log", "rb", buffering=0) as seen:
        cmd = [tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "info", "-nostats",
               *seek, "-copyts", *limit, *ffmpeg_input(path), "-map", "0:v:0", "-vf", ",".join(chain),
               "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                                **host.own_group())
        size, buf_log, times, index = w * h * 3, b"", [], 0
        try:
            while True:
                current_job.get().check()
                raw = proc.stdout.read(size)
                if len(raw) < size:
                    break
                # showinfo escreve no log antes de o quadro chegar ao pipe.
                for _ in range(200):
                    if index < len(times):
                        break
                    buf_log += seen.read(1 << 20)
                    cut = buf_log.rfind(b"\n") + 1
                    times += [float(t) for t in PTS_RE.findall(buf_log[:cut])]
                    buf_log = buf_log[cut:]
                    if index >= len(times):
                        current_job.get().cancel.wait(0.005)
                if index >= len(times):
                    raise OmniError("Não foi possível obter o PTS do quadro.")
                yield times[index] - offset, np.frombuffer(raw, np.uint8).reshape(h, w, 3)
                index += 1
            if proc.wait(30) != 0 and index == 0:
                seen.seek(0)
                raise OmniError("Falha ao decodificar o vídeo: "
                                + seen.read().decode(errors="replace").strip()[-300:])
        finally:
            proc.stdout.close()
            host.kill_tree(proc)


def extract_frame(path: str, time_s: float, max_width: int = 960, out_dir: Path | None = None) -> dict:
    """Quadro exibido no instante pedido. Retorna caminho JPEG e o PTS real."""
    p = safe_path(path)
    meta = get_metadata(str(p))
    if meta["type"] == "audio":
        raise OmniError("Arquivo sem trilha de vídeo.")
    duration = meta.get("duration_s", 0.0)
    if meta["type"] == "video" and time_s > duration + 0.05:
        raise OmniError(f"Tempo {time_s:.3f}s além da duração ({duration:.3f}s).")
    offset = meta.get("start_time_s", 0.0)
    max_width = int(np.clip(max_width, 64, 3840))

    def compute(art: Path) -> dict:
        out = art / "frame.jpg"
        for back in (0.0, 0.1, 0.5, 2.0):  # perto do fim, o último quadro começa antes do pedido
            t = max(0.0, time_s - back)
            r = run([tool("ffmpeg"), "-nostdin", "-hide_banner", "-nostats", "-y",
                     *(["-ss", f"{t:.6f}"] if t > 0 and meta["type"] == "video" else []), "-copyts",
                     *ffmpeg_input(p), "-map", "0:v:0", "-frames:v", "1",
                     "-vf", f"scale='min({max_width},iw)':-2,showinfo", "-q:v", "3",
                     "-update", "1", str(out)], check=False)
            found = PTS_RE.findall(r.stderr)
            if out.is_file() and found:
                pts = float(found[0]) - (offset if meta["type"] == "video" else 0)
                return {"path": str(out), "time_s": round(pts, 3), "requested_s": round(time_s, 3)}
        raise OmniError(f"Não foi possível extrair o quadro em {time_s:.3f}s.")

    result, _ = cached(p, "frame", {"t": round(time_s, 4), "w": max_width}, compute)
    return result


def load_frame(path: str, time_s: float, max_width: int = 960) -> tuple[np.ndarray, float]:
    info = extract_frame(path, time_s, max_width)
    img = host.read_image(info["path"])
    if img is None:
        raise OmniError("Quadro em cache ilegível; rode 'omnivision cache clean'.")
    return img, info["time_s"]


def audio_samples(path: Path, rate: int = 22050, channels: int = 1, start: float = 0.0,
                  end: float | None = None, track: int = 0) -> np.ndarray:
    """PCM float32 (n,) ou (n, canais). Limitado a 1 h por chamada para poupar RAM."""
    meta = get_metadata(str(path))
    if not meta["audio_tracks"]:
        raise OmniError("Arquivo sem trilha de áudio.")
    end = min(end if end is not None else meta.get("duration_s", 3600) + 1, start + 3600)
    r = run([tool("ffmpeg"), "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t",
             f"{max(0.05, end - start):.3f}", *ffmpeg_input(path), "-map", f"0:a:{track}",
             "-ac", str(channels), "-ar", str(rate), "-f", "f32le", "pipe:1"])
    y = np.frombuffer(r.stdout, np.float32).copy()
    if not y.size:
        raise OmniError("Trilha de áudio vazia no intervalo pedido.")
    y = np.nan_to_num(y)
    return y.reshape(-1, channels) if channels > 1 else y


def jpeg_bytes(img: np.ndarray, max_width: int = 1280, quality: int = 82) -> bytes:
    if img.shape[1] > max_width:
        img = cv2.resize(img, (max_width, round(img.shape[0] * max_width / img.shape[1])),
                         interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise OmniError("Falha ao codificar JPEG.")
    return buf.tobytes()


__all__ = ["AUDIO_EXT", "audio_samples", "duration_of", "extract_frame", "fmt_time", "get_metadata",
           "iter_frames", "jpeg_bytes", "load_frame", "parse_time"]
