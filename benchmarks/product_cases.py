#!/usr/bin/env python3
"""P6.4: seven end to end product cases with short synthetic media. Prints pass/fail with the measured evidence.

    PYTHONPATH=src python benchmarks/product_cases.py            # all seven
    PYTHONPATH=src python benchmarks/product_cases.py 5 6        # only some
    PYTHONPATH=src python benchmarks/product_cases.py --out DIR  # keep the files in DIR

Needs ffmpeg and the installed local models (TTS, Whisper, OCR, speaker diarization). Uses a temporary studio and cache.
The pass criteria below are fixed in the code before any run; a case that does not meet them is reported as failed.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FONT = "font='DejaVu Sans':expansion=none:x=(w-tw)/2"


class Checks(dict):
    """Named criteria and the values measured for them."""

    def __init__(self):
        super().__init__()
        self.evidence: dict = {}

    def check(self, name: str, ok, measured=None):
        self[name] = bool(ok)
        if measured is not None:
            self.evidence[name] = measured


def isolate(work: Path) -> None:
    """Temporary studio, cache and data; the installed models are reused through a link."""
    real = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "omnivision/models"
    (work / "data/omnivision").mkdir(parents=True, exist_ok=True)
    link = work / "data/omnivision/models"
    if real.is_dir() and not link.exists():
        link.symlink_to(real)
    os.environ["XDG_DATA_HOME"] = str(work / "data")
    os.environ["XDG_CACHE_HOME"] = str(work / "cache")
    os.environ["XDG_CONFIG_HOME"] = str(work / "config")
    os.environ["OMNIVISION_STUDIO_DIR"] = str(work / "studio")
    os.environ.setdefault("OMNIVISION_ALLOWED_DIRS", str(work))


def ffmpeg(*args) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)], check=True, timeout=900)


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def norm(text: str) -> list[str]:
    plain = "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", plain)


def recall(expected: str, heard: str) -> float:
    """Share of the expected words that were recognised."""
    want, got = norm(expected), norm(heard)
    return round(sum(w in got for w in want) / max(1, len(want)), 2)


def produced(result, suffix: str) -> Path:
    return Path(re.findall(rf'"([^"]+{re.escape(suffix)})"', json.dumps(result, ensure_ascii=False))[0])


def video_with_text(out: Path, seconds: float, texts: list[tuple[str, float, float]], audio: Path | None = None,
                    size: str = "1280x720", delay: float = 0.0, color: str = "0x111932") -> Path:
    filters = ",".join(f"drawtext={FONT}:text='{t}':fontsize=64:fontcolor=white:y=h*0.45:enable='between(t,{a},{b})'"
                       for t, a, b in texts) or "null"
    sound = ["-i", audio] if audio else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono"]
    ffmpeg("-f", "lavfi", "-i", f"color={color}:s={size}:r=30:d={seconds}", *sound, "-vf", filters,
           "-af", f"adelay={int(delay * 1000)}:all=1,apad", "-t", seconds, "-c:v", "libx264", "-preset", "veryfast",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", out)
    return out


def silences(path: Path, min_s: float = 0.8) -> list[float]:
    log = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-af", f"silencedetect=n=-40dB:d={min_s}",
                          "-f", "null", "-"], capture_output=True, text=True, check=True, encoding="utf-8").stderr
    return [float(x) for x in re.findall(r"silence_duration: ([\d.]+)", log)]


def screen_text(path, t: float) -> str:
    from omnivision import ocr
    return " ".join(i["text"] for i in ocr.extract_text(str(path), round(t, 3))["items"])


# ------------------------------------------------------------------ 1. tutorial with a warning shown for one second
def case1(work: Path, c: Checks) -> None:
    from omnivision import voice
    spec = importlib.util.spec_from_file_location("pilot_price", ROOT / "examples/pilot_price.py")
    pilot = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pilot)
    speech = Path(voice.narrate("Neste tutorial vamos configurar o aparelho. Fique atento ao aviso da bateria.")["path"])
    video = video_with_text(work / "tutorial.mp4", 20, [("Configurando o aparelho", 0.5, 3), ("Bateria em 75%", 5, 7.5),
                                                        ("Bateria em 15%", 12, 13), ("Fim do tutorial", 16, 19)], speech)

    def run(value: str, out: Path) -> tuple[int, str]:
        buffer, argv = io.StringIO(), sys.argv
        sys.argv = ["pilot_price", "--video", str(video), "--find", value, "--out", str(out)]
        try:
            with contextlib.redirect_stdout(buffer):
                return pilot.main(), buffer.getvalue()
        finally:
            sys.argv = argv

    code, text = run("15%", work / "achado")
    c.check("piloto termina com sucesso", code == 0, code)
    report = json.loads(text[text.index("\n{") + 1:])
    c.check("uma única ocorrência na tela", report["occurrences"] == 1, report["occurrences"])
    start, end = report["clip"]
    c.check("corte contém o aviso (12-13 s) com contexto", start <= 11 and end >= 14, report["clip"])
    c.check("aviso confirmado no arquivo final", report["text_confirmed_in_final"])
    c.check("três quadros de evidência", all(Path(p).is_file() for p in report["frames"].values()), len(report["frames"]))
    c.check("projeto Kdenlive gerado", Path(report["kdenlive"]).is_file())
    c.check("original intacto", report["source_unchanged"])
    code, text = run("95%", work / "controle")
    made = list((work / "controle").rglob("*.mp4"))
    c.check("controle: valor inexistente não gera trecho", code == 1 and not made and "não encontrado" in text, text.strip()[:90])


# ---------------------------------------------------------------------------------------- 2. 60 s testimonial -> Reel
TESTIMONY = [
    "Eu comecei a usar o serviço em março do ano passado.",
    "No começo eu tinha dúvida se ia funcionar para uma loja pequena como a minha.",
    "A instalação foi feita numa terça de manhã e não parou o atendimento.",
    "Na primeira semana a equipe aprendeu a registrar os pedidos sem papel.",
    "Antes a gente perdia anotações e precisava ligar de volta para o cliente.",
    "Hoje cada pedido aparece na tela assim que chega.",
    "O relatório do fim do dia mostra o que vendeu e o que ficou parado.",
    "Isso mudou a forma como eu compro do fornecedor.",
    "A entrega atrasou só uma vez, mas avisaram antes e resolveram no mesmo dia.",
    "Também gostei do suporte, que responde com paciência.",
    "Minha filha ajuda no caixa nos sábados e aprendeu em uma tarde.",
    "Os clientes perceberam que a fila ficou menor.",
    "Eu recomendo para quem tem um comércio de bairro.",
    "Comece pequeno e vá ajustando com calma.",
]
MANDATORY = TESTIMONY[8]


def case2(work: Path, c: Checks) -> None:
    from omnivision import director, media, projects, quality, timeline, transcribe, voice, workflow
    speech = voice.narrate(" ".join(TESTIMONY), pause=0.55)
    pace = speech["duration_s"] / 60  # ajusta a fala para cerca de 60 s
    speech = voice.narrate(" ".join(TESTIMONY), pause=0.55, speed=round(min(1.8, max(0.6, pace)), 2))
    total = round(speech["duration_s"] + 0.5, 2)
    video = video_with_text(work / "depoimento.mp4", total, [("Depoimento", 0, total)], Path(speech["path"]))
    before = sha(video)
    c.check("fonte com cerca de 60 s", 52 <= total <= 68, total)

    words = [w for s in transcribe.transcribe(str(video), "pt")["segments"] for w in s["words"]]
    sentences, current = [], []
    for w in words:
        current.append(w)
        if w["w"].rstrip().endswith((".", "!", "?")):
            sentences.append(current)
            current = []
    sentences += [current] if current else []
    said = [" ".join(w["w"] for w in s) for s in sentences]
    pick = lambda target: max(range(len(said)), key=lambda i: recall(target, said[i]) - 0.01 * abs(len(norm(said[i])) - len(norm(target))))
    chosen = [TESTIMONY[0], TESTIMONY[5], MANDATORY, TESTIMONY[12]]  # abertura, resultado, obrigatório e chamada
    clips, captions, at = [], [], 0.0
    for n, i in enumerate(sorted({pick(t) for t in chosen})):
        s = sentences[i]
        low = sentences[i - 1][-1]["end"] if i else 0.0
        high = sentences[i + 1][0]["start"] if i + 1 < len(sentences) else total
        a, b = max(low, s[0]["start"] - 0.15), min(high, s[-1]["end"] + 0.3)
        clips.append({"id": f"c{n}", "src": str(video), "in": round(a, 3), "out": round(b, 3), "fit": "blur"})
        captions += [{"w": w["w"], "start": round(at + w["start"] - a, 3), "end": round(at + w["end"] - a, 3)} for w in s]
        at += round((b - a) * 30) / 30
    tl = timeline.validate({"name": "reel", "fps": 30, "width": 1920, "height": 1080, "video": clips})
    tl = director.auto_reframe(tl, "reels")["timeline"]
    tl["captions"] = {"style": {}, "words": captions}
    project = projects.create_project("depoimento", sources=[str(video)])["project"]
    projects.save_timeline(project, tl, "frases escolhidas")
    final = produced(workflow.render_final(project), ".mp4")
    meta = media.get_metadata(str(final), full_check=True)
    c.check("vertical 1080x1920", (meta["video"]["width"], meta["video"]["height"]) == (1080, 1920),
            f"{meta['video']['width']}x{meta['video']['height']}")
    c.check("duração entre 15 e 21 s", 15 <= meta["duration_s"] <= 21, meta["duration_s"])
    heard = [w for s in transcribe.transcribe(str(final), "pt")["segments"] for w in s["words"]]
    heard_text = " ".join(w["w"] for w in heard)
    want, got = norm(MANDATORY), norm(heard_text)
    c.check("conteúdo obrigatório falado (>=90%)", recall(MANDATORY, heard_text) >= 0.9, recall(MANDATORY, heard_text))
    c.check("frase obrigatória com começo e fim", all(w in got for w in want[:3] + want[-3:]), heard_text)
    offsets = []
    remaining = list(heard)
    for w in captions:
        same = [h for h in remaining if norm(h["w"]) == norm(w["w"]) and abs(h["start"] - w["start"]) < 1.5]
        if same:
            h = min(same, key=lambda h: abs(h["start"] - w["start"]))
            remaining.remove(h)
            offsets.append(abs(h["start"] - w["start"]))
    offsets.sort()
    median = offsets[len(offsets) // 2] if offsets else 99
    p90 = offsets[int(len(offsets) * 0.9)] if offsets else 99
    c.check("legenda sincronizada (mediana<=0,3 s; p90<=0,6 s; >=80% casadas)",
            median <= 0.3 and p90 <= 0.6 and len(offsets) >= 0.8 * len(captions),
            f"mediana {median:.2f} s, p90 {p90:.2f} s, {len(offsets)}/{len(captions)}")
    probes = [w for w in captions if len(norm(w["w"])) == 1 and len(norm(w["w"])[0]) >= 6][::3][:4]
    seen = sum(norm(w["w"])[0] in "".join(norm(screen_text(final, (w["start"] + w["end"]) / 2))) for w in probes)
    c.check("legenda visível no quadro", probes and seen >= len(probes) - 1, f"{seen}/{len(probes)}")
    codes = [i["code"] for i in quality.review_render(str(final), tl)["technical"]]
    c.check("revisão sem fala cortada", not any("speech" in x or "cut" in x for x in codes), codes)
    c.check("original intacto", sha(video) == before)


# ---------------------------------------------------------------------------------------------------- 3. two voices
def case3(work: Path, c: Checks) -> None:
    from omnivision import transcribe, voice
    turns = [("F1", "Bom dia, eu queria saber o horário de funcionamento da biblioteca."),
             ("M2", "Claro, ela abre de segunda a sexta, das oito da manhã às seis da tarde."),
             ("F1", "E no sábado também é possível devolver os livros emprestados?"),
             ("M2", "Sim, no sábado a devolução é feita na entrada principal.")]
    over = [("F1", "Então eu vou passar lá amanhã de manhã para renovar minha carteirinha."),
            ("M2", "Espere um pouco, amanhã é feriado e o prédio estará fechado o dia inteiro.")]
    wavs = [Path(voice.narrate(t, voice=v)["path"]) for v, t in turns + over]
    from omnivision.media import get_metadata
    spans, at, inputs, delays = [], 0.5, [], []
    for i, p in enumerate(wavs):
        d = get_metadata(str(p))["duration_s"]
        start = spans[-1][0] + 1.0 if i == 5 else at  # a última fala entra por cima da anterior
        spans.append((start, start + d))
        inputs += ["-i", p]
        delays.append(f"[{i}:a]adelay={int(start * 1000)}:all=1[a{i}]")
        at = start + d + 0.8
    talk = work / "conversa.wav"
    ffmpeg(*inputs, "-filter_complex", ";".join(delays) + ";" + "".join(f"[a{i}]" for i in range(6))
           + "amix=inputs=6:normalize=0,apad=pad_dur=0.5[m]", "-map", "[m]", "-ar", "48000", talk)
    result = transcribe.extract_dialogue(str(talk), "pt")
    lines = result["lines"]
    labels, texts, edges = [], [], []
    for (v, text), (a, b) in zip(turns, spans):
        mine = [ln for ln in lines if a - 0.4 <= (ln["start"] + ln["end"]) / 2 <= b + 0.4]
        texts.append(recall(text, " ".join(ln["text"] for ln in mine)))
        labels.append((v, {ln["speaker"] for ln in mine}))
        edges.append((round(mine[0]["start"] - a, 2), round(mine[-1]["end"] - b, 2)) if mine else (9, 9))
    c.check("trechos inteligíveis (>=80% das palavras)", min(texts) >= 0.8, texts)
    c.check("começo e fim de cada trecho (desvio <=0,6 s)", all(abs(x) <= 0.6 for e in edges for x in e), edges)
    f1 = set().union(*[s for v, s in labels if v == "F1"])
    m2 = set().union(*[s for v, s in labels if v == "M2"])
    c.check("duas vozes separadas", len(f1) == 1 and len(m2) == 1 and f1 != m2, {"F1": sorted(map(str, f1)), "M2": sorted(map(str, m2))})
    cut = []
    for i, ((v, text), (a, b)) in enumerate(zip(turns, spans)):
        clip = voice.edit_audio(str(talk), keep=[[max(0, a - 0.15), b + 0.15]])["path"]
        cut.append(recall(text, " ".join(s["text"] for s in transcribe.transcribe(clip, "pt")["segments"])))
    c.check("recorte de cada trecho continua inteligível", min(cut) >= 0.8, cut)
    cross = (spans[5][0], min(spans[4][1], spans[5][1]))
    flagged = [ln for ln in lines if ln.get("uncertain") and ln["end"] > cross[0] and ln["start"] < cross[1]]
    c.check("sobreposição indicada como incerta", flagged,
            {"sobreposição_s": [round(x, 2) for x in cross], "linhas": [(ln["start"], ln["end"], ln["uncertain"]) for ln in lines
                                                                       if ln["end"] > cross[0]]})
    clean = [ln for ln, _ in zip(lines, range(99)) if ln["end"] < spans[4][0]]
    c.check("controle: falas sem sobreposição sem marca de sobreposição", not any(ln.get("overlap") for ln in clean))


# ------------------------------------------------------------------------------------------- 4. three videos montage
def case4(work: Path, c: Checks) -> None:
    from omnivision import analyze, director, media, projects, voice, workflow
    lines = {1: "Primeiro, separe os ingredientes em cima da mesa.", 2: "Depois, misture tudo até a massa ficar lisa.",
             3: "Por fim, leve ao forno e espere dourar."}
    files = {}
    for name, step in (("gravacao_a", 3), ("gravacao_b", 1), ("gravacao_c", 2)):  # nomes não indicam a ordem
        p = Path(voice.narrate(lines[step])["path"])
        d = round(media.get_metadata(str(p))["duration_s"] + 1.0, 2)
        files[name] = video_with_text(work / f"{name}.mp4", d, [(f"PASSO {step}", 0, d)], p, delay=0.5)
    before = {n: sha(p) for n, p in files.items()}
    found = {}
    for name, p in files.items():
        data = analyze.analyze(str(p), "standard")
        text = " ".join(e["text"] for e in data["events"] if e["type"] == "texto")
        found[name] = int(re.search(r"PASSO\s*(\d)", text, re.I).group(1))
    order = sorted(files, key=found.get)
    c.check("ordem justificada pelo texto na tela", [found[n] for n in order] == [1, 2, 3], {n: found[n] for n in order})
    project = projects.create_project("montagem", sources=[str(files[n]) for n in order])["project"]
    brief = {"format": "youtube", "duration_s": 0}
    tl = director.generate_timeline([str(files[n]) for n in order], brief, project=project, options={"captions": False})["timeline"]
    projects.save_timeline(project, tl, "ordem pelos passos")
    preview = produced(workflow.render_preview(project), ".mp4")
    final = produced(workflow.render_final(project), ".mp4")
    meta = media.get_metadata(str(final), full_check=True)
    used = [Path(x["src"]).stem for x in tl["video"]]
    c.check("ordem na timeline", [k for i, k in enumerate(used) if not i or used[i - 1] != k] == order, used)
    shown, pos = [], 0.0
    for name in order:
        length = sum((x["out"] - x["in"]) / x.get("speed", 1) for x in tl["video"] if Path(x["src"]).stem == name)
        m = re.search(r"PASSO\s*(\d)", screen_text(final, pos + length / 2), re.I)
        shown.append(int(m.group(1)) if m else 0)
        pos += length
    c.check("ordem no arquivo final", shown == [1, 2, 3], shown)
    gaps = silences(final)
    c.check("áudio contínuo (sem silêncio > 0,8 s)", not gaps and meta["audio_tracks"], gaps)
    c.check("prévia decodificável", media.get_metadata(str(preview), full_check=True)["integrity"]["ok"])
    project_file = produced(workflow.export_project(project, ["kdenlive"]), ".kdenlive")
    c.check("timeline editável Kdenlive", project_file.is_file(), project_file.name)
    if shutil.which("melt"):
        check = work / "melt.mp4"
        subprocess.run(["melt", str(project_file), "-consumer", f"avformat:{check}", "vcodec=libx264", "acodec=aac"],
                       check=True, capture_output=True, timeout=900)
        seconds = media.get_metadata(str(check))["duration_s"]
        c.check("Kdenlive abre e renderiza com a mesma duração", abs(seconds - meta["duration_s"]) < 0.2,
                f"{seconds} x {meta['duration_s']} s")
    c.check("originais intactos", all(sha(p) == before[n] for n, p in files.items()))


# ------------------------------------------------------------------------------------------- 5. compare two renders
def case5(work: Path, c: Checks) -> None:
    from omnivision import quality
    a, b, same = work / "render_a.mp4", work / "render_b.mp4", work / "render_a_recodificado.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=5", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=5",
           "-af", "volume=2", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", a)
    ffmpeg("-i", a, "-vf", "drawbox=c=black:t=fill:enable='between(t,2,2.999)'", "-c:v", "libx264", "-crf", "18", "-c:a", "copy", b)
    ffmpeg("-i", a, "-c:v", "libx264", "-crf", "26", "-c:a", "copy", same)
    r = quality.compare_versions(str(a), str(b))
    diffs = r.get("differences") or []
    c.check("um trecho diferente, em 2-3 s (±0,3 s)",
            len(diffs) == 1 and abs(diffs[0]["start"] - 2) <= 0.3 and abs(diffs[0]["end"] - 3) <= 0.3,
            [(d["start"], d["end"]) for d in diffs])
    c.check("quadros dos dois renders", diffs and Path(diffs[0]["frame_a"]).is_file() and Path(diffs[0]["frame_b"]).is_file()
            and sha(diffs[0]["frame_a"]) != sha(diffs[0]["frame_b"]))
    c.check("regressão indicada (A melhor que B)", r["better_technically"] == "a",
            {"a": r["a"]["issues"], "b": r["b"]["issues"], "melhor": r["better_technically"]})
    control = quality.compare_versions(str(a), str(same))
    c.check("controle: recompressão não vira diferença", control.get("differences") == [], control.get("differences"))


# ------------------------------------------------------------------------------------------------------ 6. carousel
def case6(work: Path, c: Checks) -> None:
    import numpy as np

    from omnivision import design, ocr
    slides = [{"title": "Organize sua semana", "text": "Comece pela lista de prioridades."},
              {"title": "Reserve blocos", "text": "Separe horários sem interrupção."},
              {"title": "Revise na sexta", "text": "Anote o que ficou pendente."}]
    r = design.create_carousel(slides)
    pngs = [s["png"] for s in r["slides"]]
    from omnivision.media import load_frame
    images = [load_frame(p, 0, 4096)[0] for p in pngs]
    sizes = [(i.shape[1], i.shape[0]) for i in images]
    c.check("três páginas 1080x1350", sizes == [(1080, 1350)] * 3, sizes)
    checks = [design.validate_design(s["path"]) for s in r["slides"]]
    issues = [i for v in checks for i in v["issues"]]
    c.check("margens, contraste e tamanho sem defeito", all(v["ok"] for v in checks) and not issues,
            {"notas": [v["score"] for v in checks], "problemas": [i.get("code") for i in issues]})
    read = [recall(s["title"] + " " + s["text"], " ".join(i["text"] for i in ocr.extract_text(p)["items"]))
            for s, p in zip(slides, pngs)]
    c.check("legibilidade (OCR >=90% das palavras)", min(read) >= 0.9, read)
    border = [np.concatenate([i[:24].reshape(-1, 3), i[-24:].reshape(-1, 3)]) for i in images]
    medians = [np.median(x, axis=0) for x in border]
    spread = float(max(np.abs(m - medians[0]).max() for m in medians))
    svgs = [Path(s["path"]).read_text(encoding="utf-8") for s in r["slides"]]
    fonts = [sorted(set(re.findall(r"font-family:'([^']+)'", s))) for s in svgs]
    colors = [set(re.findall(r'fill="(#[0-9A-Fa-f]{6})"', s)) for s in svgs]
    c.check("consistência: mesma fonte, cores e fundo", fonts[0] and fonts[0] == fonts[1] == fonts[2] and colors[0] == colors[1] == colors[2]
            and spread <= 6, {"fontes": fonts[0], "cores": len(colors[0]), "desvio_fundo": spread})


# --------------------------------------------------------------------------------------- 7. change only one caption
def case7(work: Path, c: Checks) -> None:
    import numpy as np

    from omnivision import media, projects, timeline, workflow
    video = work / "fonte.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=9", "-f", "lavfi", "-i", "sine=f=330:r=48000:d=9",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", video)
    before = sha(video)
    words = [{"w": w, "start": s, "end": s + 0.9} for w, s in (("Bem", 0.3), ("vindos.", 1.3), ("Oferta", 3.5), ("especial.", 4.5),
                                                               ("Até", 6.5), ("logo.", 7.5))]
    tl = timeline.validate({"name": "legendas", "fps": 30, "width": 640, "height": 360,
                            "video": [{"id": f"c{i}", "src": str(video), "in": i * 3, "out": i * 3 + 3} for i in range(3)],
                            "captions": {"words": words}})
    project = projects.create_project("legendas", sources=[str(video)])["project"]
    version = projects.save_timeline(project, tl, "original")["version"]
    first = workflow.render_final(project)
    one = produced(first, ".mp4")
    old = sha(one)
    workflow.correct_captions(project, {"especial": "imperdível"})
    second = workflow.render_final(project)
    two = produced(second, ".mp4")
    now = projects.manifest(project)["timeline_version"]
    c.check("versão nova da timeline", now == version + 1, f"{version} -> {now}")
    kept = projects.load_timeline(project, version)["captions"]["words"]
    c.check("versão anterior e entrega preservadas", one != two and sha(one) == old and kept[3]["w"] == "especial.", [one.name, two.name])
    c.check("original intacto", sha(video) == before)
    reused, total = second.get("segments_reused"), second.get("segments")
    c.check("trechos de vídeo reaproveitados", total and total >= 3 and reused == total, f"{reused}/{total}")

    def diff(t: float) -> float:
        x, y = (media.load_frame(str(p), t, 640)[0].astype(np.int16) for p in (one, two))
        band = np.abs(x - y).max(axis=2)
        return round(float((band > 40).mean() * 100), 3)

    # o bloco "Oferta especial." fica na tela de 3,5 a 5,4 s: fora dele nada pode mudar
    outside = [diff(t) for t in (0.8, 1.8, 3.2, 7.0, 8.0)]
    changed = diff(5.0)
    c.check("só a legenda alterada muda na imagem", max(outside) <= 0.05 and changed >= 0.3,
            {"fora_%px": outside, "dentro_%px": changed})
    read = screen_text(two, 5.0)
    c.check("texto novo na tela", "imperdivel" in "".join(norm(read)), read)


CASES = {1: ("tutorial com aviso curto", case1), 2: ("depoimento 60 s para Reel", case2), 3: ("conversa com duas vozes", case3),
         4: ("montagem de três vídeos", case4), 5: ("comparar dois renders", case5), 6: ("carrossel", case6),
         7: ("alterar uma legenda", case7)}


def run(work: Path, numbers: list[int]) -> dict[int, dict]:
    """Runs the cases; the environment must already be isolated."""
    results = {}
    for n in numbers:
        name, fn = CASES[n]
        folder = work / f"caso{n}"
        folder.mkdir(parents=True, exist_ok=True)
        checks, started, error = Checks(), time.monotonic(), ""
        try:
            fn(folder, checks)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            traceback.print_exc()
        results[n] = {"name": name, "passed": not error and bool(checks) and all(checks.values()), "error": error,
                      "checks": dict(checks), "evidence": checks.evidence, "seconds": round(time.monotonic() - started, 1)}
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cases", nargs="*", type=int, choices=[[], *CASES], help="default: all")
    ap.add_argument("--out", type=Path, help="where to leave the files (default: a new temporary folder)")
    args = ap.parse_args()
    work = (args.out or Path(tempfile.mkdtemp(prefix="omnivision-cases-"))).resolve()
    work.mkdir(parents=True, exist_ok=True)
    isolate(work)
    results = run(work, args.cases or list(CASES))
    for n, r in results.items():
        print(f"\ncaso {n} - {r['name']}: {'PASSOU' if r['passed'] else 'FALHOU'} ({r['seconds']} s)")
        if r["error"]:
            print(f"  erro: {r['error']}")
        for name, ok in r["checks"].items():
            measured = r["evidence"].get(name)
            print(f"  [{'ok' if ok else 'FALHA'}] {name}" + (f": {json.dumps(measured, ensure_ascii=False, default=str)}" if measured is not None else ""))
    passed = sum(r["passed"] for r in results.values())
    print(f"\n{passed}/{len(results)} casos passaram. Arquivos em {work}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
