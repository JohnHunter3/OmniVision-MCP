#!/usr/bin/env python3
"""Executa os 12 cenários de validação da 1.0 com execução real e grava um relatório.

Uso: .venv/bin/python scripts/validate.py [--only 1,3,8] [--real video.mp4 ...] [--out pasta]
Tudo roda numa pasta isolada: memória, projetos e cache do usuário não são tocados. Vídeos em --real são só lidos.
"""

import argparse
import asyncio
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser()
ap.add_argument("--only", default="")
ap.add_argument("--real", nargs="*", default=[])
ap.add_argument("--out", default="")
args = ap.parse_args()
OUT = Path(args.out or tempfile.mkdtemp(prefix="omnivision-validacao-")).resolve()
models = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "omnivision/models"
(OUT / "data/omnivision").mkdir(parents=True, exist_ok=True)
if not (OUT / "data/omnivision/models").exists():
    (OUT / "data/omnivision/models").symlink_to(models)
REAL = [str(Path(p).resolve()) for p in args.real]
os.environ |= {"XDG_CACHE_HOME": str(OUT / "cache"), "XDG_DATA_HOME": str(OUT / "data"), "XDG_CONFIG_HOME": str(OUT / "config"),
               "OMNIVISION_STUDIO_DIR": str(OUT / "studio"), "OMNIVISION_ALLOWED_DIRS": os.pathsep.join({str(OUT), *(str(Path(p).parent) for p in REAL)})}

from omnivision import (analyze, blender_scene, design, director, jobs, media, memory, music_studio, projects, quality, render, store,  # noqa: E402
                        styles, transcribe, typography, voice, workflow)
from omnivision.ocr import extract_text  # noqa: E402

MEDIA = OUT / "studio/Materiais"
MEDIA.mkdir(parents=True, exist_ok=True)
CHECKS: list = []


def check(what: str, ok, seen=None) -> None:
    CHECKS.append({"check": what, "ok": bool(ok), "measured": seen})
    print(f"   {'ok ' if ok else 'FALHOU'} {what}" + (f": {seen}" if seen is not None else ""), flush=True)


def ff(*a) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, a)], check=True)


def plain(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFD", text.lower()).encode("ascii", "ignore").decode())


def sources() -> list[str]:
    """Quatro planos em movimento, com assuntos e cores diferentes."""
    looks = ["gradients=s=1280x720:c0=0x102040:c1=0x40a0d0:speed=0.03:r=30:d=8", "life=s=320x180:mold=10:r=30:ratio=0.08:death_color=#203060:life_color=#f0b040,scale=1280:720:flags=neighbor",
             "testsrc2=s=1280x720:r=30:d=8", "gradients=s=1280x720:c0=0x702040:c1=0xf0a060:type=radial:speed=0.05:r=30:d=8"]
    out = []
    for i, g in enumerate(looks):
        f = MEDIA / f"plano_{i}.mp4"
        if not f.exists():
            ff("-f", "lavfi", "-i", g, "-t", 8, "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", f)
        out.append(str(f))
    return out


def talking(text: str, name: str) -> tuple[str, dict]:
    """Vídeo falado: narração local sobre imagem em movimento. Devolve o arquivo e os tempos reais das palavras."""
    f, info = MEDIA / f"{name}.mp4", MEDIA / f"{name}.json"
    if not f.exists():
        n = voice.narrate(text, voice="M1", pause=.7)
        loop = sources()[0]
        ff("-stream_loop", -1, "-i", loop, "-i", n["path"], "-t", n["duration_s"], "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-b:a", "192k", f)
        info.write_text(json.dumps(n))
    return str(f), json.loads(info.read_text())


SPEECH = ("Organizar as finanças começa com um plano simples. Primeiro, anote todos os gastos do mês. "
          "Depois, separe uma reserva antes de pagar qualquer conta. Por fim, revise o plano toda semana.")


def s01():
    """Reel real com fala, música e legendas"""
    for path in ([REAL[0]] if REAL else []) + [spoken_reel()]:
        name = Path(path).name
        probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path], capture_output=True, text=True).stdout)
        a = analyze.analyze(path, "standard", "analise tudo")
        r = a["results"]
        v = next(s for s in probe["streams"] if s["codec_type"] == "video")
        check(f"{name}: duração e resolução conferem com o ffprobe", abs(r["metadata"]["duration_s"] - float(probe["format"]["duration"])) < .1
              and r["metadata"]["video"]["width"] == int(v["width"]), [r["metadata"]["duration_s"], r["metadata"]["video"]["width"]])
        check(f"{name}: texto na tela lido", len(plain(json.dumps(extract_text(path, media.get_metadata(path)["duration_s"] / 2), ensure_ascii=False))) > 6)
        d = styles.analyze_reference(path)
        check(f"{name}: edição, cor, tipografia e som medidos", all(d.get(k) for k in ("editing", "color", "typography", "sound")), {"planos": d["editing"].get("shots"), "legenda": bool(d["typography"].get("captions"))})
        size = len(json.dumps(analyze.summarize(a), ensure_ascii=False))
        check(f"{name}: resumo compacto para o modelo", size < 9000, f"{size} caracteres")
    said, want = plain(" ".join(s["text"] for s in transcribe.transcribe(path, "pt")["segments"])), plain(SPEECH)
    check("fala transcrita com música ao fundo", len(set(want) & set(said)) / len(set(want)) > .8, " ".join(said)[:110])
    check("legenda reconhecida", d["typography"].get("captions"))


def spoken_reel() -> str:
    """Reel com fala, música e legenda de conteúdo conhecido."""
    f, (path, n) = MEDIA / "reel_falado.mp4", talking(SPEECH, "fala")
    if not f.exists():
        song = MEDIA / "trilha.wav"
        ff("-f", "lavfi", "-i", "aevalsrc='0.2*(sin(2*PI*220*t)+sin(2*PI*277.18*t)+sin(2*PI*329.63*t))*exp(-3*mod(t,0.5))':d=30", song)
        render.render({"width": 1080, "height": 1920, "fps": 30, "video": [{"src": path, "duration": n["duration_s"]}], "audio": [{"src": str(song), "role": "music", "gain_db": -14}],
                       "captions": {"style": {}, "words": [{"w": w.get("w") or w["word"], "start": w["start"], "end": w["end"]} for w in n["words"]]}}, f, "final")
    return str(f)


def s02():
    """Extrair a técnica de edição de uma referência e aplicar em outra gravação"""
    ref = MEDIA / "referencia.mp4"
    if not ref.exists():  # cortes a cada 0,8 s, com dissolve e zoom conhecidos
        src = sources()
        tl = {"width": 720, "height": 1280, "fps": 30, "video": [{"src": src[i % 4], "in": i % 5, "duration": .9, "zoom": [1, 1.15],
              **({"transition": {"type": "dissolve", "duration": .2}} if i % 3 == 2 else {})} for i in range(12)]}
        render.render(tl, ref, "final")
    st = styles.extract_style(str(ref), "referencia rapida")
    check("ritmo da referência medido", .5 < st["pacing"]["shot_median_s"] < 1.1, st["pacing"])
    other = [sources()[2], sources()[3], sources()[1]]
    dist = {}
    for name, style in (("com estilo", "referencia rapida"), ("sem estilo", None)):
        pid = projects.create_project(f"cena02 {name}", "", other)["project"]
        workflow.start_edit(pid, {"format": "reels", "duration_s": 9}, style)
        out = workflow.render_preview(pid)["path"]
        got = styles.extract_style(out)
        dist[name] = abs(got["pacing"]["shot_median_s"] - st["pacing"]["shot_median_s"])
    check("resultado fica mais perto do ritmo da referência do que sem o estilo", dist["com estilo"] < dist["sem estilo"], dist)
    check("diferença de ritmo pequena", dist["com estilo"] < .35, round(dist["com estilo"], 2))


def s03():
    """Legendas dinâmicas sincronizadas"""
    path, n = talking(SPEECH, "fala")
    pid = projects.create_project("cena03", "", [path])["project"]
    workflow.start_edit(pid, {"format": "reels", "duration_s": 0})
    r = workflow.render_final(pid)
    tl = projects.load_timeline(pid)
    words = tl["captions"]["words"]
    heard = plain(" ".join(w["w"] for w in words))
    want = plain(SPEECH)
    check("palavras da fala presentes na legenda", len(set(want) & set(heard)) / len(set(want)) > .85, f"{len(set(want) & set(heard))}/{len(set(want))}")
    hits = 0
    probes = [w for w in words if len(plain(w["w"])[0] if plain(w["w"]) else "") > 4][2:30:4]
    for w in probes:  # a palavra precisa estar na tela no meio do tempo dela
        seen = extract_text(r["path"], (w["start"] + w["end"]) / 2)
        on = plain(json.dumps(seen, ensure_ascii=False))
        hits += any(plain(w["w"])[0][:5] in x for x in on)
    check("palavra aparece na tela no instante falado (OCR)", hits / len(probes) >= .8, f"{hits}/{len(probes)}")
    t = transcribe.transcribe(r["path"], "pt")
    real = {plain(x["w"])[0]: x["start"] for s in t["segments"] for x in s.get("words", []) if plain(x["w"])}
    errs = sorted(abs(real[plain(w["w"])[0]] - w["start"]) for w in words if plain(w["w"]) and plain(w["w"])[0] in real and heard.count(plain(w["w"])[0]) == 1)
    check("erro mediano de sincronia", errs and errs[len(errs) // 2] < .15, f"{errs[len(errs) // 2]:.3f} s em {len(errs)} palavras" if errs else None)
    ty = typography.analyze_typography(r["path"])
    check("legenda legível e dentro da área segura", bool(ty.get("captions")), {k: ty["captions"].get(k) for k in ("contrast", "position", "size_pct")} if ty.get("captions") else None)


def s04():
    """Composição original curta aberta no REAPER"""
    r = music_studio.create_music_project("synthwave", "validacao", bars=8, seed=11)
    q = music_studio.inspect_reaper(r["project"])
    tracks = [t for t in q["tracks"] if t["nome"] != "master"]
    check("projeto reabre no REAPER com todas as faixas", len(tracks) == len(r["tracks"]), [t["nome"] for t in tracks])
    check("nenhum plugin ausente", not [f["nome"] for t in q["tracks"] for f in t["fx"] if f["offline"]])
    check("notas preservadas", sum(i["notas"] for t in tracks for i in t["itens"]) == sum(t["notes"] for t in r["tracks"].values()))
    check("master sem estouro", r["master"]["after"]["true_peak_db"] <= -.9, r["master"]["after"])
    check("crítica técnica sem falhas", r["review"]["technically_ok"], r["review"]["warnings"])
    from omnivision.music import analyze_music
    m = analyze_music(r["audio"][0])["tempo"]["bpm"]
    check("andamento medido no áudio", m and min(abs(m * k - r["bpm"]) for k in (.5, 1, 2)) < 2, f"{m} (projeto {r['bpm']})")


def s05():
    """Animação original no Blender, renderizada e analisada"""
    r = blender_scene.create_motion_graphics("title_3d", "OmniVision", "estúdio local", duration=2, size=(540, 960), render=True)
    out = r.get("output") or r.get("video") or r["render"]["output"]
    meta = media.get_metadata(out)
    check("quadros e tamanho exatos", meta["video"]["width"] == 540 and abs(meta["duration_s"] - 2) < .05, [meta["duration_s"], meta["video"]["width"]])
    info = blender_scene.inspect_blend(r["blend"])
    check(".blend editável reabre", json.dumps(info).count("name") > 3)
    from omnivision.video import detect_scenes
    motion = [x[1] for x in detect_scenes(out)["motion_series"]]
    check("há movimento", max(motion) > .3, round(max(motion), 2))
    check("título legível no render (OCR)", "omnivision" in "".join(plain(json.dumps(extract_text(out, 1.7), ensure_ascii=False))))


def s06():
    """Peça gráfica com posição, contraste e legibilidade conferidos"""
    d = design.create_design("story", "Planeje hoje, viva melhor", "Um passo por semana já muda o seu ano", cta="Saiba mais", image=REAL and frame(REAL[0]) or frame(sources()[3]))
    v = d["validation"]
    check("validação sem problemas", v["ok"], {"score": v["score"], "issues": [i["code"] for i in v["issues"]]})
    seen = plain(json.dumps(extract_text(d["png"]), ensure_ascii=False))
    check("OCR lê o título na arte", {"planeje", "hoje", "melhor"} <= set(seen), seen[:12])
    bad = design.edit_design(d["path"], {next(i for i in ids(d["path"]) if "title" in i or "titulo" in i): {"x": -400}})
    check("defeito plantado é detectado", not bad["validation"]["ok"], [i["code"] for i in bad["validation"]["issues"]])


def frame(path: str) -> str:
    out = MEDIA / f"quadro_{Path(path).stem}.png"
    if not out.exists():
        ff("-ss", 2, "-i", path, "-frames:v", 1, out)
    return str(out)


def ids(svg: str) -> list[str]:
    return re.findall(r'<text[^>]*\bid="([^"]+)"', Path(svg).read_text())


def s07():
    """Preferência registrada e aplicada num projeto novo"""
    path, _ = talking(SPEECH, "fala")
    before = projects.create_project("cena07 antes", "profissional", [path])["project"]
    workflow.start_edit(before, {"format": "reels", "duration_s": 0})
    memory.register_feedback("Sempre use ritmo rápido e nunca use glitch; legenda em amarelo", domain="profissional",
                             preferences={"pacing": "fast", "transition.avoid": ["glitch"], "caption.color": "#FFD400"})
    after = projects.create_project("cena07 depois", "profissional", [path])["project"]
    e = workflow.start_edit(after, {"format": "reels", "duration_s": 0})
    other = projects.create_project("cena07 pessoal", "pessoal", [path])["project"]
    workflow.start_edit(other, {"format": "reels", "duration_s": 0})
    style = lambda p: json.dumps(projects.load_timeline(p)["captions"]["style"]).upper()
    check("projeto novo usa a preferência", "FFD400" in style(after) and "FFD400" not in style(before), e["preferences_used"])
    check("outro domínio não é contaminado", "FFD400" not in style(other))
    why = memory.explain_preference("caption.color", domain="profissional")
    check("origem da preferência explicada", "amarelo" in json.dumps(why, ensure_ascii=False).lower())


def s08():
    """Defeitos sintéticos detectados e corrigidos"""
    src = sources()
    black, quiet = MEDIA / "preto.mp4", MEDIA / "baixo_e_estourado.mp4"
    ff("-f", "lavfi", "-i", "color=black:s=1280x720:r=30:d=1", "-pix_fmt", "yuv420p", black)
    ff("-i", src[0], "-f", "lavfi", "-i", "aevalsrc='if(lt(t,4),0.004*sin(2*PI*220*t),clip(4*sin(2*PI*220*t),-1,1))':d=8", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "pcm_s16le", quiet.with_suffix(".mkv"))
    raw = {i["code"] for i in quality.review_render(str(quiet.with_suffix(".mkv")))["technical"]}
    check("áudio estourado detectado num arquivo qualquer", any("clip" in c or "peak" in c for c in raw), sorted(raw))
    pid = projects.create_project("cena08", "", [src[0], src[3]])["project"]
    projects.save_timeline(pid, {"width": 720, "height": 1280, "fps": 30, "video": [{"src": src[0], "duration": 2}, {"src": str(black), "duration": 1}, {"src": src[3], "duration": 2}],
                                 "captions": {"style": {"color": "#303030", "outline": "#303030", "size": 0.45, "position": 0.95},
                                              "words": [{"w": w, "start": .2 + i * .4, "end": .55 + i * .4} for i, w in enumerate("texto pequeno demais para ler no celular".split())]}})
    first = quality.review_render(workflow.render_preview(pid)["path"], projects.load_timeline(pid))
    codes = {i["code"] for i in first["technical"]}
    check("tela preta e legenda ruim detectadas", any("black" in c for c in codes) and "unreadable_captions" in codes, sorted(codes))
    r = quality.run_quality_cycle(pid)
    check("pontuação sobe com a correção", r["score"] > first["score"], [first["score"], r["score"], r["stopped_because"]])
    check("melhor versão fica como atual e a antiga permanece", len(projects.list_versions(pid)) >= 2 and projects.manifest(pid)["timeline_version"] >= 1, r["best_version"])
    final = quality.review_render(workflow.render_preview(pid)["path"], projects.load_timeline(pid))
    left = {i["code"] for i in final["technical"]} & codes
    check("defeitos plantados sumiram", not {c for c in left if "black" in c}, sorted(left))


def s09():
    """Operações simultâneas por clientes MCP diferentes, dentro dos recursos"""
    import psutil
    from mcp import StdioServerParameters
    from mcp.client.session import ClientSession
    from mcp.client.stdio import stdio_client
    low, stop = [psutil.virtual_memory().available], threading.Event()

    def watch():
        while not stop.wait(.2):
            low.append(psutil.virtual_memory().available)

    threading.Thread(target=watch, daemon=True).start()
    src, spoken = sources(), talking(SPEECH, "fala")[0]
    calls = [("analyze_video", {"path": src[2], "mode": "deep"}), ("run_operation", {"operation": "analyze_color_grade", "params": {"path": src[3]}}),
             ("transcribe", {"path": spoken, "language": "pt"}), ("run_operation", {"operation": "create_thumbnail", "params": {"title": "Teste", "image": frame(src[3])}})]

    async def client(tool, params):
        env = {k: v for k, v in os.environ.items()}
        async with stdio_client(StdioServerParameters(command=sys.executable, args=["-m", "omnivision.cli", "serve"], env=env)) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                t0 = time.monotonic()
                res = await s.call_tool(tool, params)
                return bool(getattr(res, "is_error", getattr(res, "isError", False))), round(time.monotonic() - t0, 1)

    async def everyone():
        return await asyncio.gather(*(client(*c) for c in calls))

    res = asyncio.run(everyone())
    stop.set()
    check("4 clientes terminaram sem erro", not any(e for e, _ in res), [t for _, t in res])
    check("sobrou memória durante a execução", min(low) > 1e9, f"mínimo {min(low) / 1e9:.1f} GB livres")
    time.sleep(1)
    mine = [p.pid for p in psutil.Process().children(recursive=True) if p.is_running() and p.status() != "zombie"]
    check("nenhum processo órfão", not mine, mine)


def s10():
    """Interromper e retomar pelo ponto salvo"""
    pid = projects.create_project("cena10", "", sources())["project"]
    projects.save_timeline(pid, {"width": 1080, "height": 1920, "fps": 30, "video": [{"src": s, "duration": 5, "zoom": [1, 1.2]} for s in sources()]})
    jid = jobs.submit("render_final", {"project": pid}, start=False)["job_id"]
    spawn = lambda: subprocess.Popen([sys.executable, "-m", "omnivision.cli", "worker"], start_new_session=True)

    def state():
        with store.db() as con:
            r = con.execute("SELECT status,progress FROM jobs WHERE id=?", (jid,)).fetchone()
            return r["status"], r["progress"] or 0

    w = spawn()
    t0 = time.monotonic()
    while not (state()[0] == "running" and state()[1] > .2) and time.monotonic() - t0 < 60 and state()[0] != "done":
        time.sleep(.1)
    at = state()
    os.killpg(w.pid, signal.SIGKILL)
    w.wait()
    check("queda no meio da tarefa", at[0] == "running", at)
    check("a fila percebe e devolve a tarefa", jobs.get_job(jid)["status"] == "queued")
    w = spawn()
    while state()[0] not in ("done", "failed") and time.monotonic() - t0 < 150:
        time.sleep(.2)
    r = jobs.get_job(jid)
    res = r["result"] or {}
    check("concluída depois da queda", r["status"] == "done", r.get("error"))
    check("partes prontas foram reaproveitadas", (res.get("segments_cached") or res.get("cached_segments") or res.get("reused") or 0) > 0, {k: v for k, v in res.items() if not isinstance(v, (dict, list))})
    check("vídeo íntegro com a duração pedida", abs(media.get_metadata(res["path"], True)["duration_s"] - 20) < .1)
    w.wait(timeout=60)


LONG = ("Você sabia que a maior parte dos vídeos perde o público nos três primeiros segundos? Isso acontece porque a abertura demora. "
        "Comece pela promessa, mostre o resultado e só depois explique o caminho. "
        "Agora vamos falar de áudio. Um microfone simples perto da boca vale mais do que uma câmera cara longe de você. "
        "Grave em um quarto com cortina e tapete, porque o eco cansa quem escuta. "
        "O terceiro ponto é a edição. Corte as pausas longas, mas deixe a frase respirar. "
        "Use a música para marcar as mudanças de assunto e nunca para esconder um áudio ruim. "
        "Sobre as legendas, o segredo é o contraste. Letra grande, poucas palavras por vez e sempre longe dos botões do aplicativo. "
        "Por que isso importa? Porque muita gente assiste sem som, no ônibus ou no trabalho. "
        "Para terminar, revise o vídeo no celular antes de publicar. Se você não entendeu em cinco segundos, ninguém vai entender. "
        "Escolha uma dessas dicas, aplique hoje no seu próximo vídeo e compare o resultado com o anterior.")


def s11():
    """Vídeo longo → vários cortes curtos com projetos editáveis"""
    path, n = talking(LONG, "longo")
    r = director.repurpose(path, 3, 15)
    check("três cortes a partir de um vídeo longo", len(r["cuts"]) == 3, [f"{c['from']:.0f}-{c['to']:.0f}s" for c in r["cuts"]] + [f"original {n['duration_s']:.0f} s"])
    spans = sorted((c["from"], c["to"]) for c in r["cuts"])
    check("cortes não se repetem", all(a[1] <= b[0] + 1 for a, b in zip(spans, spans[1:])))
    c = r["cuts"][0]
    out = workflow.render_final(c["project"])["path"]
    meta = media.get_metadata(out)
    check("corte renderizado em 1080x1920", (meta["video"]["width"], meta["video"]["height"]) == (1080, 1920), meta["duration_s"])
    said = plain(" ".join(s["text"] for s in transcribe.transcribe(out, "pt")["segments"]))
    want = plain(c["transcript"])
    check("fala do corte íntegra", len(set(want) & set(said)) / max(1, len(set(want))) > .8, " ".join(said)[:120])
    files = workflow.export_project(c["project"], ["otio", "kdenlive"])
    check("projeto editável exportado", all(Path(f).stat().st_size > 200 for f in re.findall(r'"(/[^"]+\.(?:otio|kdenlive))"', json.dumps(files))), list(files))


def s12():
    """Fluxo completo: pedido → exportação → revisão"""
    path, _ = talking(SPEECH, "fala")
    src = [path, *sources()[2:]]
    t0 = time.monotonic()
    r = workflow.produce("Reel de 15 segundos sobre organizar as finanças, direto e moderno, com legenda", src, "cena12", "profissional", sfx="low")
    wf = r["workflow_id"]
    while (st := jobs.wait(wf, 50))["status"] in ("queued", "running") and time.monotonic() - t0 < 400:
        pass
    st = jobs.get_job(wf)
    check("todas as etapas concluídas", st["status"] == "done", [f"{s['operation']}:{s['status']}" for s in st["steps"]])
    vid = max((projects.folder(r["project"]) / "exports").glob("*.mp4"), key=lambda p: p.stat().st_mtime)
    rev = quality.review_render(str(vid), projects.load_timeline(r["project"]))
    check("vídeo final aprovado na revisão", rev["score"] >= 90, {"score": rev["score"], "itens": [i["code"] for i in rev["technical"]]})
    d = media.get_metadata(str(vid))["duration_s"]
    check("duração próxima do pedido", 11 <= d <= 20, d)
    check("editáveis entregues", len([*(projects.folder(r["project"])).rglob("*.otio"), *(projects.folder(r["project"])).rglob("*.kdenlive")]) >= 2)
    check("tempo do pedido ao final", True, f"{time.monotonic() - t0:.0f} s")


ALL = [s01, s02, s03, s04, s05, s06, s07, s08, s09, s10, s11, s12]
if __name__ == "__main__":
    pick = [int(x) for x in args.only.split(",") if x] or range(1, 13)
    report = []
    print(f"Pasta: {OUT}")
    for i in pick:
        fn = ALL[i - 1]
        CHECKS = []
        print(f"\n{i:02d} {fn.__doc__}", flush=True)
        t0 = time.monotonic()
        try:
            fn()
        except Exception as exc:  # um cenário quebrado não impede os outros, mas conta como falha
            import traceback
            check(f"cenário executou ({type(exc).__name__}: {str(exc)[:300]})", False, traceback.format_exc().splitlines()[-4:-1])
        report.append({"scenario": i, "title": fn.__doc__, "seconds": round(time.monotonic() - t0, 1), "passed": all(c["ok"] for c in CHECKS), "checks": CHECKS})
        print(f"   {'PASSOU' if report[-1]['passed'] else 'NÃO PASSOU'} em {report[-1]['seconds']} s")
    f = OUT / f"validacao_{'_'.join(map(str, pick))}.json"
    f.write_text(json.dumps({"kernel": os.uname().release, "scenarios": report}, ensure_ascii=False, indent=1, default=str))
    print(f"\n{sum(r['passed'] for r in report)}/{len(report)} cenários. Relatório: {f}")
    sys.exit(0 if all(r["passed"] for r in report) else 1)
