"""Controle de qualidade: mede a entrega, separa defeito técnico de escolha artística e corrige em ciclos limitados."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import cv2
import numpy as np

from . import projects
from .core import OmniError, config, ffmpeg_input, heavy_slot, report, run, safe_path, tool
from .media import extract_frame, get_metadata, iter_frames
from .presentation import black_margins, pause_plan
from .timeline import duration, layout, validate

WEIGHT = {"alta": 25, "media": 10, "baixa": 3}
NOTE = "Defeitos `technical` são medidos; itens `artistic` podem ser intencionais e nunca são corrigidos sozinhos."


def _issue(code: str, severity: str, message: str, kind: str = "technical", **data) -> dict:
    return {"code": code, "severity": severity, "kind": kind, "message": message, **data}


# ------------------------------------------------------------------------------- vídeo
def _scan_video(p: Path, meta: dict) -> list[dict]:
    """Tela preta, congelamento, blocos de compressão e instabilidade numa única leitura."""
    out, prev, still, dark = [], None, None, None
    blocks, last, lit = [], 0.0, True
    scanned = padded = 0
    combined = 0.0
    fps = min(12.0, meta["video"].get("fps_avg") or 12.0)

    def close(kind: str, a: float | None, b: float, minimum: float) -> None:
        if a is not None and b - a >= minimum:
            edge = a < 0.2 or b > meta["duration_s"] - 0.2
            if kind == "black_frames" and lit:  # há algo claro em todo o trecho: letreiro sobre preto, pode ser de propósito
                out.append(_issue(kind, "baixa", f"tela escura só com detalhes claros de {a:.2f} a {b:.2f} s", "artistic",
                                  start=round(a, 2), end=round(b, 2)))
            elif kind == "black_frames":
                out.append(_issue(kind, "baixa" if edge and b - a < 0.7 else "alta", f"tela preta de {a:.2f} a {b:.2f} s",
                                  start=round(a, 2), end=round(b, 2)))
            else:
                out.append(_issue(kind, "media", f"imagem parada de {a:.2f} a {b:.2f} s", "artistic", start=round(a, 2), end=round(b, 2)))

    for t, f in iter_frames(p, 480, fps=fps):
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        scanned += 1
        if (fraction := black_margins(g)) >= .40:
            padded += 1
            combined += fraction
        if g.mean() < 8 and np.percentile(g, 99) < 24:
            if dark is None:
                dark, lit = t, True
            lit = lit and float((g > 96).mean()) > 0.0003
        else:
            close("black_frames", dark, t, 0.08)
            dark = None
        if prev is not None:
            if cv2.absdiff(g, prev).max() <= 3 and g.mean() >= 8:
                still = last if still is None else still
            else:
                close("frozen", still, t, 1.5)
                still = None
        prev, last = g, t
    end = meta["duration_s"]
    close("black_frames", dark, end, 0.08)
    close("frozen", still, end, 1.5)
    if padded >= 3 and padded >= .7 * scanned:
        avg = combined / padded
        out.append(_issue("portrait_bars", "media", f"Faixas pretas ocupam cerca de {avg:.0%} da altura. Revise a composição vertical antes de recortar.",
                          "artistic", mean_bar_fraction=round(avg, 3), frame_share=round(padded / scanned, 3)))
    for q in (0.2, 0.5, 0.8):  # blocos 8x8: energia nas bordas da grade contra o resto, em resolução original
        from .media import load_frame
        g = cv2.cvtColor(load_frame(str(p), end * q, 0 or 4096)[0], cv2.COLOR_BGR2GRAY).astype(np.float32)
        d = np.abs(np.diff(g, axis=1))[:, : (g.shape[1] - 1) // 8 * 8]
        # mediana entre os blocos: compressão marca a grade toda; uma borda de arte alinhada em 8 px, só um ponto
        cols = np.median(d.mean(axis=0).reshape(-1, 8), axis=0)
        blocks.append(float(cols[7] / (np.median(np.delete(cols, 7)) + 0.3)))
    if np.median(blocks) > 1.8:
        out.append(_issue("compression", "media", "blocos de compressão visíveis", ratio=round(float(np.median(blocks)), 2)))
    return out


def _audio_issues(p: str, target: float | None) -> list[dict]:
    from .audio import analyze_audio, loudness
    out, a, l = [], analyze_audio(p), loudness(p)
    lufs, tp = l.get("integrated_lufs"), l.get("true_peak_dbtp")
    if lufs is None or lufs < -55:
        return [_issue("silent_audio", "media", "a faixa de áudio está em silêncio", "artistic")]
    count = a["clipping"]["region_count"]
    if count or (tp is not None and tp > 0.1):
        out.append(_issue("clipping", "alta", f"distorção por pico em {count} trecho(s), true peak {tp} dBTP", true_peak=tp))
    elif tp is not None and tp > -0.5:
        out.append(_issue("true_peak", "baixa", f"pico verdadeiro alto: {tp} dBTP", true_peak=tp))
    goal = target if target is not None else -14
    if abs(lufs - goal) > (1.5 if target is not None else 4):
        out.append(_issue("loudness", "media", f"volume em {lufs} LUFS (alvo {goal})", lufs=lufs, target=goal))
    corr = (a.get("stereo") or {}).get("correlation")
    if corr is not None and corr < -0.2:
        out.append(_issue("phase", "alta", f"cancelamento de fase em mono (correlação {corr})", correlation=corr))
    if plan := pause_plan(a.get("duration_s", 0), a.get("silences", [])):
        out.append(_issue("pause_budget", "media",
                          f"Pausas longas somam {plan['long_pauses_s']:.1f} s. Confira os cortes sugeridos na fonte e preserve o tempo de leitura.",
                          "artistic", **plan))
    for s in a.get("silences", []):
        if s["end"] - s["start"] > 1.5:
            out.append(_issue("silence", "baixa", f"silêncio de {s['start']:.1f} a {s['end']:.1f} s", "artistic", start=s["start"], end=s["end"]))
    return out[:14]


def _speech_cuts(tl: dict) -> list[dict]:
    """Cortes da timeline que caem no meio de uma fala da mídia original."""
    from .audio import detect_speech
    out, fps = [], tl["fps"]
    clips = list(zip(tl["video"], layout(tl)))
    for i, (c, pos) in enumerate(clips):
        if c["mute"] or c["src"].startswith("color:") or c.get("freeze"):
            continue
        m = get_metadata(c["src"])
        if m["type"] != "video" or not m["audio_tracks"]:
            continue
        try:
            segs = detect_speech(c["src"])["segments"]
        except OmniError:
            return []
        for edge, t, other in (("in", c["in"], clips[i - 1][0] if i else None), ("out", c["out"], clips[i + 1][0] if i + 1 < len(clips) else None)):
            if other and other["src"] == c["src"] and abs((other["out"] if edge == "in" else other["in"]) - t) < 0.06:
                continue  # emenda contínua: a fala segue no clipe vizinho
            hit = next((s for s in segs if s["start"] + 0.08 < t < s["end"] - 0.08), None)
            if hit:
                at = (pos["start"] + (0 if edge == "in" else pos["frames"])) / fps
                out.append(_issue("cut_word", "alta", f"fala possivelmente cortada em {at:.2f} s", at=round(at, 2), clip=c["id"], edge=edge,
                                  source_time=t, speech=[hit["start"], hit["end"]]))
    return out


def _unread(tl: dict, items: list[dict]) -> tuple[int, int] | None:
    """Palavras da legenda que deveriam estar na tela e o OCR não achou. Só acusa quando some a maioria."""
    from .ocr import _norm
    want = {_norm(w["w"]) for w in tl["captions"]["words"]}
    want = {w for w in want if len(w) >= 4}
    if len(want) < 4:
        return None
    seen = " ".join(_norm(i["text"]) for i in items)
    found = sum(w in seen for w in want)
    return (found, len(want)) if found < 0.35 * len(want) else None


def _touches_edge(p: str, item: dict) -> bool:
    """A caixa do OCR tem folga e encosta na borda antes das letras: só é corte se a faixa da borda não for lisa."""
    from .media import load_frame
    x, y, w, h = item["bbox"]
    for t in (item["start"], (item["start"] + item["end"]) / 2):
        g = cv2.cvtColor(load_frame(p, t, 4096)[0], cv2.COLOR_BGR2GRAY)
        fh, fw = g.shape
        rows = slice(max(0, int(y * fh)), int(np.ceil((y + h) * fh)))
        cols = slice(max(0, int(x * fw)), int(np.ceil((x + w) * fw)))
        kx, ky = max(2, round(fw * 0.006)), max(2, round(fh * 0.006))
        strips = ((x < 0.01, g[rows, :kx]), (x + w > 0.99, g[rows, -kx:]), (y < 0.01, g[:ky, cols]), (y + h > 0.99, g[-ky:, cols]))
        if any(near and s.size and int(s.max()) - int(s.min()) > 24 for near, s in strips):
            return True
    return False


def _text_issues(p: str, tl: dict | None) -> list[dict]:
    from .typography import analyze_typography
    t = analyze_typography(p)
    out, table = [], {"contraste baixo": ("low_contrast_text", "media"), "pequeno para celular": ("small_text", "media"),
                      "encosta na borda ou está cortado": ("text_cut", "alta"), "rápido demais para ler": ("fast_text", "media"),
                      "em área que a interface do app pode cobrir": ("unsafe_text", "baixa")}
    ours = " ".join([w["w"] for w in tl["captions"]["words"]] + [x["text"] for x in tl["titles"]]).lower() if tl else ""
    for i in t["items"]:
        for prob in i["problems"]:
            code, sev = table[prob]
            if code == "text_cut" and not _touches_edge(p, i):
                continue
            mine = bool(ours) and i["text"].lower().split()[0].strip(".,!?") in ours if i["text"].split() else False
            out.append(_issue(code, sev, f"{prob}: “{i['text'][:40]}”", at=i["start"], ours=mine))
    if tl and (lost := _unread(tl, t["items"])):
        out.append(_issue("unreadable_captions", "alta", f"legenda ilegível: a leitura automática achou só {lost[0]} de {lost[1]} palavras", found=lost[0], expected=lost[1]))
    out += [_issue("text_overlap", "alta", f"textos sobrepostos: “{a[:30]}” e “{b[:30]}”") for a, b in t["overlapping"]]
    seen: dict[str, dict] = {}
    for x in out:  # um item por tipo, com contagem
        if x["code"] in seen:
            seen[x["code"]]["count"] = seen[x["code"]].get("count", 1) + 1
        else:
            seen[x["code"]] = x
    return list(seen.values())


def validate_media(path: str, expected: dict | None = None) -> dict:
    """Validação rápida do arquivo: abre, decodifica inteiro, resolução, fps, duração e trilhas.
    expected: {width, height, fps, duration_s, audio: true}."""
    p = safe_path(path)
    meta = get_metadata(str(p), True)
    issues, e = [], expected or {}
    r = run([tool("ffmpeg"), "-v", "error", "-nostdin", *ffmpeg_input(p), "-f", "null", "-"], check=False)
    if r.returncode or r.stderr.strip():
        issues.append(_issue("decode", "alta", "erros ao decodificar: " + r.stderr.decode(errors="replace").strip()[:200]))
    v = meta.get("video") or {}
    num, _, den = str(v.get("sample_aspect_ratio") or "").partition(":")
    if num.isdigit() and den.isdigit() and int(num) and int(den) and abs(int(num) / int(den) - 1) > 0.02:
        issues.append(_issue("pixel_aspect", "media", f"pixels não quadrados ({num}:{den}): a imagem aparece esticada ou espremida"))
    for k in ("width", "height"):
        if k in e and v.get(k) != e[k]:
            issues.append(_issue("resolution", "alta", f"{k} {v.get(k)} (esperado {e[k]})"))
    if "fps" in e and abs((v.get("fps_avg") or 0) - e["fps"]) > 0.02:
        issues.append(_issue("fps", "media", f"{v.get('fps_avg')} fps (esperado {e['fps']})"))
    if "duration_s" in e and abs(meta.get("duration_s", 0) - e["duration_s"]) > 0.15:
        issues.append(_issue("duration", "alta", f"{meta.get('duration_s')} s (esperado {e['duration_s']:.2f})"))
    if e.get("audio") and not meta["audio_tracks"]:
        issues.append(_issue("no_audio", "alta", "falta a trilha de áudio"))
    if v and meta["audio_tracks"] and (ad := meta["audio_tracks"][0].get("duration_s")) and abs(ad - meta["duration_s"]) > 0.25:
        issues.append(_issue("av_length", "media", f"áudio e vídeo têm durações diferentes ({ad} e {meta['duration_s']} s)"))
    return {"valid": not any(i["severity"] == "alta" for i in issues), "issues": issues, "type": meta["type"],
            "duration_s": meta.get("duration_s"), "video": {k: v.get(k) for k in ("codec", "width", "height", "fps_avg")} if v else None}


def _sync_error(p: str, tl: dict) -> float | None:
    """Atraso entre o áudio entregue e o da mídia original no maior clipe com som próprio."""
    from .media import audio_samples
    best = None
    for c, pos in zip(tl["video"], layout(tl)):
        if not c["mute"] and c["speed"] == 1 and not c["src"].startswith("color:") and get_metadata(c["src"]).get("audio_tracks") \
                and pos["frames"] / tl["fps"] > 1.5 and (best is None or pos["frames"] > best[1]["frames"]):
            best = (c, pos)
    if not best:
        return None
    c, pos = best
    sr, d = 8000, min(8.0, pos["frames"] / tl["fps"] - 0.4)
    at = pos["start"] / tl["fps"] + 0.2
    a = audio_samples(Path(c["src"]), sr)[int((c["in"] + 0.2) * sr):][:int(d * sr)]
    b = audio_samples(Path(p), sr)[int(at * sr):][:int(d * sr)]
    n = min(len(a), len(b))
    if n < sr or a[:n].std() < 1e-4:
        return None
    a, b = (x[:n] - x[:n].mean() for x in (a, b))
    size = 2 ** int(np.ceil(np.log2(2 * n)))
    corr = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)
    k = int(np.abs(corr).argmax())
    strength = abs(corr[k]) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9)
    return round((k if k < size / 2 else k - size) / sr, 3) if strength > 0.3 else None


def review_render(path: str, timeline: dict | None = None, checks: list[str] | None = None) -> dict:
    """Revisão técnica de uma entrega. Com a timeline, também confere duração, sincronia e falas cortadas.
    checks: file, video, audio, text, speech (padrão: todos)."""
    p = str(safe_path(path))
    tl = validate(copy.deepcopy(timeline)) if timeline else None
    checks = checks or ["file", "video", "audio", "text", "speech"]
    expected = {"width": None, "height": None}
    meta = get_metadata(p)
    issues: list[dict] = []
    if "file" in checks:
        expected = {"duration_s": duration(tl), "audio": True, "fps": tl["fps"]} if tl else {}
        issues += validate_media(p, expected)["issues"]
        if tl and (v := meta.get("video")) and abs(v["width"] / v["height"] - tl["width"] / tl["height"]) > 0.01:
            issues.append(_issue("aspect", "alta", "proporção diferente da timeline"))
        if (v := meta.get("video")) and min(v["width"], v["height"]) < 700:
            issues.append(_issue("low_resolution", "baixa", f"resolução baixa para entrega ({v['width']}x{v['height']})"))
    if meta["type"] == "video" and "video" in checks:
        report(0.2, "imagem")
        issues += _scan_video(Path(p), meta)
    if meta["audio_tracks"] and "audio" in checks:
        report(0.5, "áudio")
        issues += _audio_issues(p, tl["mix"]["target_lufs"] if tl else None)
        if tl and (lag := _sync_error(p, tl)) is not None and abs(lag) > 0.06:
            issues.append(_issue("av_sync", "alta", f"áudio deslocado {lag * 1000:.0f} ms", lag_s=lag))
    if meta["type"] in ("video", "image") and "text" in checks:
        report(0.7, "textos")
        issues += _text_issues(p, tl)
    if tl and "speech" in checks:
        issues += _speech_cuts(tl)
    if tl:  # telas pretas pedidas na edição não são defeito
        allowed = _dark_spans(tl)
        issues = [i for i in issues if not (i["code"] in ("black_frames", "frozen") and any(
            a - 0.15 <= i["start"] and i["end"] <= b + 0.15 for a, b in allowed))]
    technical = [i for i in issues if i["kind"] == "technical"]
    score = max(0, 100 - sum(WEIGHT[i["severity"]] for i in technical))
    order = {"alta": 0, "media": 1, "baixa": 2}
    report(1.0, "revisão pronta")
    return {"path": p, "score": score, "approved": not any(i["severity"] == "alta" for i in technical), "technical": sorted(
        technical, key=lambda i: order[i["severity"]]), "artistic": [i for i in issues if i["kind"] == "artistic"], "note": NOTE}


def _dark_spans(tl: dict) -> list[tuple[float, float]]:
    out, fps = [], tl["fps"]
    for c, pos in zip(tl["video"], layout(tl)):
        a, b = pos["start"] / fps, (pos["start"] + pos["frames"]) / fps
        if c["src"].startswith("color:") or c.get("freeze") or Path(c["src"]).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            out.append((a, b))
        if c.get("transition", {}).get("type") == "fade":
            out.append((a, a + c["transition"]["duration"]))
    return out


# ------------------------------------------------------------------------------ correção
FIX = {"loudness": "ajustar o volume final ao alvo", "clipping": "baixar o limite de pico", "true_peak": "baixar o limite de pico",
       "cut_word": "mover o corte para fora da fala", "unreadable_captions": "legenda branca com fundo, maior e na área segura", "low_contrast_text": "legenda com fundo", "small_text": "aumentar o texto",
       "unsafe_text": "levar o texto para a área segura", "text_cut": "diminuir e recentralizar o texto", "fast_text": "menos palavras por bloco",
       "text_overlap": "separar títulos e legendas", "black_frames": "retirar o trecho preto da mídia", "phase": "somar o clipe em mono"}
AUTO = {"unreadable_captions", "loudness", "clipping", "true_peak", "cut_word", "low_contrast_text", "small_text", "unsafe_text", "text_cut", "fast_text",
        "text_overlap", "black_frames"}


def suggest_corrections(review: dict) -> list[dict]:
    """Ações para os defeitos técnicos; `automatic` indica o que apply_corrections sabe fazer."""
    out = []
    for i in review["technical"]:
        ours = i.get("ours", True)
        out.append({"code": i["code"], "action": FIX.get(i["code"], "rever a mídia de origem ou renderizar de novo"),
                    "automatic": i["code"] in AUTO and ours, "severity": i["severity"], "issue": i})
    return out


def apply_corrections(timeline: dict, corrections: list[dict]) -> dict:
    """Aplica na timeline (não no vídeo) as correções automáticas. Devolve o que mudou."""
    tl, done = validate(copy.deepcopy(timeline)), []
    st = tl["captions"]["style"]
    for c in corrections:
        if not c.get("automatic"):
            continue
        i, code = c["issue"], c["code"]
        if code == "loudness":
            wrong = i["target"] - i["lufs"]
            tl["mix"]["target_lufs"] = float(np.clip(tl["mix"]["target_lufs"], -24, -11))
            done.append(f"volume final volta ao alvo ({wrong:+.1f} dB)")
        elif code in ("clipping", "true_peak"):
            tl["mix"]["true_peak_db"] = max(-3.0, tl["mix"]["true_peak_db"] - 0.7)
            for clip in tl["video"] + tl["audio"]:
                clip["gain_db"] = min(clip["gain_db"], 6)
            done.append(f"limite de pico em {tl['mix']['true_peak_db']:.1f} dB")
        elif code == "cut_word":
            k = next((n for n, x in enumerate(tl["video"]) if x["id"] == i["clip"]), None)
            if k is None:
                continue
            clip, (a, b) = tl["video"][k], i["speech"]
            total = get_metadata(clip["src"])["duration_s"]
            if i["edge"] == "out":  # completa a fala se faltar pouco; senão corta antes dela
                clip["out"] = min(total, b + 0.1) if b - clip["out"] < 1.5 else max(clip["in"] + 0.3, a - 0.05)
            else:
                clip["in"] = max(0.0, a - 0.1) if clip["in"] - a < 1.5 else min(clip["out"] - 0.3, b + 0.05)
            done.append(f"corte do clipe {clip['id']} movido para fora da fala")
        elif code == "low_contrast_text":
            st |= {"style": "box"} if st.get("style") != "box" else {"color": "#FFFFFF", "outline": "#000000"}
            for t in tl["titles"]:
                t["style"] |= {"color": "#FFFFFF", "outline": "#000000"}
            done.append("texto branco com fundo escuro")
        elif code == "unreadable_captions":
            st |= {"style": "box", "color": "#FFFFFF", "outline": "#000000", "size": max(1.0, float(st.get("size", 1))),
                   "position": float(np.clip(st.get("position", .7), .2, .72))}
            done.append("legenda branca com fundo, em tamanho legível e na área segura")
        elif code == "small_text":
            st["size"] = min(1.8, float(st.get("size", 1)) * 1.25)
            for t in tl["titles"]:
                t["style"]["size"] = min(2.5, float(t["style"].get("size", 1)) * 1.25)
            done.append("texto maior")
        elif code == "unsafe_text":
            st["position"] = float(np.clip(st.get("position", .7), .2, .72))
            for t in tl["titles"]:
                t["style"]["position"] = float(np.clip(t["style"].get("position", .3), .2, .72))
            done.append("texto dentro da área segura")
        elif code == "text_cut":
            st["size"] = max(.6, float(st.get("size", 1)) * .8)
            for t in tl["titles"]:
                t["style"]["size"] = max(.5, float(t["style"].get("size", 1)) * .8)
            done.append("texto menor para caber no quadro")
        elif code == "fast_text":
            st["density"] = "low"
            done.append("menos palavras por bloco")
        elif code == "text_overlap":
            st["position"] = .72
            for t in tl["titles"]:
                t["style"]["position"] = .28
            done.append("títulos em cima e legendas embaixo")
        elif code == "black_frames":
            done += _drop_black(tl, i)
    return {"timeline": validate(tl), "applied": list(dict.fromkeys(done))}


def _drop_black(tl: dict, issue: dict) -> list[str]:
    """Corta da mídia o trecho preto que apareceu na entrega."""
    fps = tl["fps"]
    for k, (c, pos) in enumerate(zip(tl["video"], layout(tl))):
        a, b = pos["start"] / fps, (pos["start"] + pos["frames"]) / fps
        if c["src"].startswith("color:") or issue["end"] <= a + .02 or issue["start"] >= b - .02:
            continue
        x = c["in"] + max(0, issue["start"] - a) * c["speed"] - 0.04
        y = c["in"] + (min(b, issue["end"]) - a) * c["speed"] + 0.04
        parts = [c | {"out": round(x, 3)}, {k2: v for k2, v in c.items() if k2 != "transition"} | {"in": round(y, 3), "id": c["id"] + "b"}]
        parts = [q for q in parts if q["out"] - q["in"] > 0.25]
        if parts:
            tl["video"][k:k + 1] = parts
            return [f"trecho preto retirado do clipe {c['id']}"]
        if len(tl["video"]) > 1:
            del tl["video"][k]
            return [f"clipe preto {c['id']} retirado"]
    return []


def run_quality_cycle(project: str, quality: str = "preview", iterations: int = 0, checks: list[str] | None = None) -> dict:
    """Renderiza, revisa e corrige até aprovar, parar de melhorar ou atingir o limite. Fica com a melhor versão."""
    from .perf import mode
    from .render import render
    limit = min(5, iterations or min(3, mode()["iterations"] + 1))  # sem pedido explícito, no máximo 2 correções
    tl, best, rounds = projects.load_timeline(project), None, []
    version = projects.manifest(project)["timeline_version"]
    for k in range(limit):
        out = projects.out_file(project, "previews" if quality == "preview" else "exports", f"ciclo_v{version:03d}.mp4")
        render(tl, out, quality)
        skip_res = quality == "preview"
        rev = review_render(str(out), tl, checks)
        if skip_res:
            rev["technical"] = [i for i in rev["technical"] if i["code"] != "low_resolution"]
            rev["score"] = max(0, 100 - sum(WEIGHT[i["severity"]] for i in rev["technical"]))
        item = {"round": k + 1, "version": version, "score": rev["score"], "path": str(out),
                "issues": [i["code"] for i in rev["technical"]]}
        rounds.append(item)
        improved = best is None or rev["score"] > best["score"]
        if improved:
            best = item | {"review": rev, "timeline": tl}
        if not rev["technical"]:
            reason = "sem defeitos técnicos"
            break
        if not improved:
            reason = "a correção não melhorou o resultado"
            break
        fixes = [c for c in suggest_corrections(rev) if c["automatic"]]
        if not fixes:
            reason = "restam itens sem correção automática"
            break
        if k + 1 == limit:
            reason = "limite de ciclos"
            break
        r = apply_corrections(tl, fixes)
        if json.dumps(r["timeline"], sort_keys=True) == json.dumps(tl, sort_keys=True):
            reason = "nenhuma correção mudou a timeline"
            break
        tl, item["applied"] = r["timeline"], r["applied"]
        version = projects.save_timeline(project, tl, "autocorreção: " + "; ".join(r["applied"]))["version"]
    current = projects.manifest(project)["timeline_version"]
    if current != best["version"]:  # a melhor versão continua sendo a atual
        projects.restore_version(project, best["version"])
    rev = best["review"]
    data = {"project": project, "best_version": best["version"], "score": best["score"], "path": best["path"], "stopped_because": reason,
            "rounds": rounds, "remaining": rev["technical"], "artistic": rev["artistic"][:10]}
    data["report"] = projects.write_report(project, "qualidade.json", data)
    projects.log_event(project, "ciclo de qualidade", score=best["score"], rounds=len(rounds))
    return data


# ------------------------------------------------------------------------------ comparação
def compare_versions(a: str, b: str) -> dict:
    """Compara duas entregas. VMAF/SSIM/PSNR e trechos diferentes (com tempo e quadros) só quando o conteúdo é o
    mesmo (duração e proporção iguais)."""
    x, y = safe_path(a), safe_path(b)
    ma, mb = get_metadata(str(x)), get_metadata(str(y))
    ra, rb = review_render(str(x)), review_render(str(y))
    out: dict = {"a": {"score": ra["score"], "issues": [i["code"] for i in ra["technical"]], "size_mb": round(x.stat().st_size / 1e6, 2)},
                 "b": {"score": rb["score"], "issues": [i["code"] for i in rb["technical"]], "size_mb": round(y.stat().st_size / 1e6, 2)}}
    va, vb = ma.get("video"), mb.get("video")
    same = va and vb and abs(ma["duration_s"] - mb["duration_s"]) < 0.1 and abs(va["width"] / va["height"] - vb["width"] / vb["height"]) < 0.01
    out["better_technically"] = "a" if ra["score"] > rb["score"] else "b" if rb["score"] > ra["score"] else "empate"
    if same:
        out["fidelity_of_b_to_a"] = fidelity(str(x), str(y))
        out["differences"] = _differences(x, y)
    else:
        out["fidelity_of_b_to_a"] = {"available": False, "reason": "conteúdos com duração ou proporção diferentes não são comparáveis quadro a quadro"}
    return out


def _differences(a: Path, b: Path, limit: int = 20) -> list[dict]:
    """Trechos em que a imagem de dois renders difere, com um quadro de cada. Ruído de compressão não conta:
    só pixels com diferença forte (>40 de 255), em pelo menos 0,5% do quadro, a 10 amostras por segundo."""
    pre = "fps=10,scale=320:180,format=gray,setpts=PTS-STARTPTS"
    with heavy_slot():
        res = run([tool("ffmpeg"), "-hide_banner", "-nostats", "-nostdin", *ffmpeg_input(a), *ffmpeg_input(b), "-filter_complex",
                   f"[0:v]{pre}[a];[1:v]{pre}[b];[a][b]blend=all_mode=difference,lut=y='if(gt(val,40),255,0)',"
                   "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-", "-f", "null", "-"]).stdout.decode()
    spans: list[list[float]] = []
    for t, level in re.findall(r"pts_time:([\d.]+)\s+lavfi\.signalstats\.YAVG=([\d.]+)", res):
        t, share = float(t), float(level) / 255
        if share < 0.005:
            continue
        if spans and t - spans[-1][1] < 0.25:
            spans[-1][1:] = [t + 0.1, max(spans[-1][2], share)]
        else:
            spans.append([t, t + 0.1, share])
    out = []
    for start, end, share in spans[:limit]:
        t = round((start + end - 0.1) / 2, 3)
        out.append({"start": round(start, 2), "end": round(end, 2), "changed_area": round(share, 4),
                    "frame_a": extract_frame(str(a), t, 960)["path"], "frame_b": extract_frame(str(b), t, 960)["path"]})
    return out


def fidelity(reference: str, distorted: str) -> dict:
    """VMAF, SSIM e PSNR de uma cópia contra a referência (mesma edição)."""
    r, d = safe_path(reference), safe_path(distorted)
    v = get_metadata(str(r))["video"]
    pre = f"scale={v['width']}:{v['height']}:flags=bicubic,fps={v.get('fps_avg') or 30},format=yuv420p,setpts=PTS-STARTPTS"
    out: dict = {}
    with heavy_slot():
        res = run([tool("ffmpeg"), "-hide_banner", "-nostats", "-nostdin", *ffmpeg_input(d), *ffmpeg_input(r), "-filter_complex",
                   f"[0:v]{pre},split=2[d1][d2];[1:v]{pre},split=2[r1][r2];[d1][r1]ssim[s];[d2][r2]psnr[p]",
                   "-map", "[s]", "-map", "[p]", "-f", "null", "-"]).stderr.decode(errors="replace")
        if m := re.search(r"SSIM.*All:([\d.]+)", res):
            out["ssim"] = round(float(m.group(1)), 4)
        if m := re.search(r"PSNR.*average:([\d.]+|inf)", res):
            out["psnr_db"] = m.group(1) if m.group(1) == "inf" else round(float(m.group(1)), 2)
        res = run([tool("ffmpeg"), "-hide_banner", "-nostats", "-nostdin", *ffmpeg_input(d), *ffmpeg_input(r), "-lavfi",
                   f"[0:v]{pre}[d];[1:v]{pre}[r];[d][r]libvmaf=n_threads={config().threads}:n_subsample=3", "-f", "null", "-"],
                  check=False).stderr.decode(errors="replace")
        if m := re.search(r"VMAF score: ([\d.]+)", res):
            out["vmaf"] = round(float(m.group(1)), 2)
        else:  # muitos FFmpeg de distribuição vêm sem libvmaf: diga isso em vez de sumir com o campo
            out["vmaf"] = None
            out["vmaf_note"] = ("este FFmpeg não tem libvmaf; use SSIM e PSNR"
                                if "No such filter" in res else "o VMAF não pôde ser calculado neste arquivo")
    return out
