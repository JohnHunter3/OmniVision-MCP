"""Jornada integrada da 4.0 (PLANO-MESTRE, "Resultado que define a 4.0"), com mídia sintética e estúdio temporário.

Só compõe o que já existe. Critérios fixados antes da medição (um por passo):
 1  campanha criada e construída pelo código da 3.0 abre no atual: todas as peças "pronta", nada a reconstruir
 2  nos vídeos da campanha, a busca do produto acha o preço na tela e na fala, com instante e o valor no trecho;
    a peça piloto tem 20-45 s (fora do modo curto)
 3  en e es gravados e construídos sem divergência de fatos; dublagem completa em ao menos um; preço trocado é barrado
 4  trecho degradado: piso de ruído cai >= 3 dB, fora do trecho nada muda, original intacto
 5  duas aberturas diferentes a partir de referência autorizada, sem usar a mídia dela
 6  vinheta 3D composta; vídeo de origem intacto
 7  preço 337,30 -> 347,30: só dependentes refeitos; 337,80 preservado; fala gravada antiga bloqueia; aprovação
    invalidada; traduções antigas apontadas; versões anteriores de idioma intactas
 8  tarefa cancelada após a primeira peça e retomada: nada refeito nem duplicado
 9  pacote sem caminho pessoal reabre em outra pasta/HOME, com o estúdio original fora do lugar, e renderiza
10  comparação com a peça inicial produzida
11  extensão de exemplo executada
12  métricas fictícias importadas; repetir o arquivo não soma

Uso: PYTHONPATH=src python benchmarks/studio_journey.py [--curto] [--manter PASTA]
--curto: peça e carrosséis mínimos, sem Blender nem dublagem (usado pelo teste).
"""

from __future__ import annotations

import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# src/ do fechamento da 3.0. Vai no repositório porque aquele commit só existe no histórico local do mantenedor.
PREVIOUS = REPO / "benchmarks" / "data" / "omnivision-3.0-src.tar.gz"
OLD, NEW, OTHER = "R$ 337,30", "R$ 347,30", "R$ 337,80"
SAY = {OLD: "trezentos e trinta e sete reais e trinta centavos",
       NEW: "trezentos e quarenta e sete reais e trinta centavos",
       OTHER: "trezentos e trinta e sete reais e oitenta centavos"}

# peça piloto: (texto, título, clipe de demonstração, en, es). {p} é o preço na tradução.
SCENES = [
    ("Conheça o plano mensal da loja.", "", "azul",
     "Meet the store's monthly plan.", "Conoce el plan mensual de la tienda."),
    ("O plano mensal sai por {preco}.", "Plano {preco}", "verde",
     "The monthly plan is {p}.", "El plan mensual cuesta {p}."),
    ("Veja como funciona na prática.", "", "roxo", "See how it works.", "Mira cómo funciona."),
    ("Escolha o plano e ative pela internet.", "", "azul",
     "Choose the plan and activate it online.", "Elige el plan y actívalo por internet."),
    ("O pacote completo sai por {preco_outro}.", "Completo {preco_outro}", "verde",
     "The full package is {p2}.", "El paquete completo cuesta {p2}."),
    ("Fale com a loja e peça hoje.", "", "roxo", "Talk to the store and order today.",
     "Habla con la tienda y pide hoy."),
    ("As condições estão no site da loja.", "", "azul", "The terms are on the store website.",
     "Las condiciones están en la web de la tienda."),
]

OLD_BUILD = """
import json, sys
import omnivision
from omnivision import assets, campaign
spec = json.load(open(sys.argv[1], encoding="utf-8"))
assets.declare_rights(spec["media"], ["publicacao", "edicao"])
name = campaign.define_campaign("Campanha anterior", spec["data"], spec["pieces"], spec["brand"], spec["sources"])["campaign"]
made = campaign.build_campaign(name)
print(json.dumps({"campaign": name, "code": omnivision.__file__, "built": made["built"], "blocked": made["blocked"],
                  "failed": made["failed"],
                  "fp": {p["id"]: p["fingerprint"] for p in campaign.campaign_status(name)["pieces"]}}))
"""

REOPEN = """
import json, sys
from pathlib import Path
from omnivision import campaign, projects, render, review, quality
a = json.loads(sys.argv[1])
checked = campaign.verify_campaign_package(a["delivery"])
opened = {}
for key, package in a["packages"].items():
    got = review.import_package(package)
    tl = projects.load_timeline(got["project"])
    out = projects.out_file(got["project"], "previews", f"{key}.mp4")
    made = render.render(tl, out, quality="preview")
    opened[key] = {"unlinked": got["unlinked_media"], "valid": quality.validate_media(str(out))["valid"],
                   "duration_s": made["duration_s"], "versions": len(projects.list_versions(got["project"]))}
print(json.dumps({"delivery_ok": checked["ok"], "files": checked["files"], "pieces": checked["pieces"],
                  "problems": checked["problems"], "opened": opened}))
"""


def isolate(root: Path) -> None:
    real = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "omnivision/models"
    (root / "data/omnivision").mkdir(parents=True)
    if real.is_dir():
        (root / "data/omnivision/models").symlink_to(real)
    for var, sub in (("XDG_CACHE_HOME", "cache"), ("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config")):
        os.environ[var] = str(root / sub)
    os.environ["OMNIVISION_STUDIO_DIR"] = str(root / "studio")
    os.environ["OMNIVISION_ALLOWED_DIRS"] = str(root)


def child(code: str, argument: str, source: Path, env: dict | None = None) -> dict:
    done = subprocess.run([sys.executable, "-c", code, argument], capture_output=True, text=True, timeout=900,
                          env=os.environ | {"PYTHONPATH": str(source)} | (env or {}), cwd=tempfile.gettempdir(), encoding="utf-8")
    if done.returncode:
        raise RuntimeError(done.stderr[-1500:])
    return json.loads(done.stdout.strip().splitlines()[-1])


def main(root: Path, short: bool) -> dict:
    from omnivision import (assets, campaign, copilot, extensions, jobs, localize, metrics, offers, projects, quality, restore,
                            review, styles, voice)
    from omnivision import blender_scene, director
    from omnivision.core import content_id, run, tool

    out: dict = {"passos": {}, "nao_coberto": []}
    state: dict = {}

    def step(key: str):
        def wrap(fn):
            began = time.monotonic()
            try:
                ok, evidence = fn()
            except Exception as exc:  # um passo que quebra é resultado, e os seguintes ainda dizem algo
                ok, evidence = False, f"{type(exc).__name__}: {exc}"[:700]
            out["passos"][key] = {"ok": bool(ok), "evidencia": evidence, "s": round(time.monotonic() - began, 1)}
            print(f"[{key}] {'ok' if ok else 'FALHOU'} {out['passos'][key]['s']} s", file=sys.stderr, flush=True)
        return wrap

    def ffmpeg(*args: str) -> None:
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *args])

    def pieces_dir() -> Path:
        return projects.folder(state["campaign"]) / "pieces"

    def artifacts() -> dict:
        return {str(f.relative_to(pieces_dir())): (content_id(f), f.stat().st_mtime_ns)
                for f in pieces_dir().glob("*/*/*") if f.suffix in (".mp4", ".png")}

    def video_of(pid: str) -> Path:
        fp = next(p["fingerprint"] for p in campaign.campaign_status(state["campaign"])["pieces"] if p["id"] == pid)
        return pieces_dir() / pid / fp / "video.mp4"

    # ------------------------------------------------------------------ material autorizado (sintético)
    media = root / "material autorizado"
    media.mkdir()
    clips = {}
    for name, color in (("azul", "navy"), ("verde", "darkgreen"), ("roxo", "purple")):
        clips[name] = str(media / f"{name}.mp4")
        ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=360x640:r=24:d=14,drawbox=color={color}@0.7:t=fill",
               "-pix_fmt", "yuv420p", clips[name])
    # referência autorizada: planos curtos e cores próprias, nunca usada como material
    reference = str(media / "referencia.mp4")
    colors = ["red", "yellow", "cyan", "white", "orange", "green", "magenta", "gray"]
    ffmpeg(*[a for c in colors for a in ("-f", "lavfi", "-i", f"color={c}:s=360x640:r=24:d=0.9")],
           "-filter_complex", f"concat=n={len(colors)}:v=1:a=0", "-pix_fmt", "yuv420p", reference)
    # O "depoimento" é voz sintética M2 fazendo o papel de gravação. A transcrição local às vezes parte o preço
    # ("330 e R$ 7,30"): style="natural" grava tomadas até uma ser entendida como pedido, e o número é relatado.
    made = voice.narrate(f"O plano mensal custa {OLD}.", voice="M2", language="pt", style="natural")
    said, takes = made["path"], made["blocks"][0]["take"] + 1
    recorded = str(media / "depoimento.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=0x223344:s=360x640:r=24", "-i", said, "-shortest", "-pix_fmt", "yuv420p", recorded)

    scenes = SCENES[:2] + SCENES[4:5] if short else SCENES
    pilot = {"id": "piloto", "kind": "video", "role": "gancho", "scenes": [
        {"text": t, "source": clips[c]} | ({"title": title} if title else {}) for t, title, c, _, _ in scenes]}

    def video(pid, role, text, source, **scene):
        return {"id": pid, "kind": "video", "role": role, "scenes": [{"text": text, "source": source, **scene}]}

    def carousel(pid, argument, slides):
        return {"id": pid, "kind": "carousel", "argument": argument, "slides": slides}

    pieces = [pilot, carousel("car_preco", "preço", [{"title": "Plano mensal", "text": "{preco}"}, "Peça hoje"]),
              carousel("car_outro", "completo", [{"title": "Completo", "text": "{preco_outro}"}, "Peça hoje"])]
    pieces.append({"id": "depoimento", "kind": "video", "role": "depoimento",
                   "scenes": [{"text": "O plano mensal custa {preco}.", "source": recorded, "speech": True,
                               "says": {"preco": OLD}}]})
    if not short:
        pieces += [
            video("demo", "demonstração", "Veja como funciona na prática.", clips["azul"]),
            video("outro", "oferta", "O pacote completo sai por {preco_outro}.", clips["verde"]),
            video("bastidor", "bastidores", "Por dentro da nossa loja.", clips["roxo"]),
            carousel("car_uso", "uso", ["Escolha o plano", "Ative pela internet", "Peça hoje"]),
        ]
    brand = {"palette": ["#101828", "#FFD400", "#FFFFFF"], "pronunciation": SAY}
    originals = {p: content_id(Path(p)) for p in [*clips.values(), reference, recorded]}

    @step("01_campanha_anterior")
    def _():
        old = root / "codigo-3.0"
        old.mkdir()
        subprocess.run(["tar", "-xzf", str(PREVIOUS), "-C", str(old)], check=True)
        spec = root / "spec.json"
        spec.write_text(json.dumps({"media": str(media), "data": {"preco": OLD, "preco_outro": OTHER},
                                    "pieces": pieces, "brand": brand, "sources": [*clips.values(), recorded]}),
                        encoding="utf-8")
        made = child(OLD_BUILD, str(spec), old / "src")
        state.update(campaign=made["campaign"], fp=made["fp"])
        status = campaign.campaign_status(state["campaign"])["pieces"]
        plan = campaign.plan_campaign(state["campaign"])
        state["initial"] = root / "piloto_inicial.mp4"
        shutil.copy2(video_of("piloto"), state["initial"])
        same = {p["id"]: p["fingerprint"] for p in status} == made["fp"]
        return (made["code"].startswith(str(old)) and len(made["built"]) == len(pieces) and same
                and plan["build"] == 0 and plan["reuse"] == len(pieces)), {
            "codigo": PREVIOUS.name, "construidas_3.0": made["built"], "bloqueadas": made["blocked"],
            "no_atual": {"reaproveitar": plan["reuse"], "construir": plan["build"], "impressoes_iguais": same}}

    @step("02_preco_tela_e_fala")
    def _():
        folder = root / "busca"
        folder.mkdir()
        for p in campaign.campaign_status(state["campaign"])["pieces"]:
            if p["kind"] == "video":
                shutil.copy2(video_of(p["id"]), folder / f"{p['id']}.mp4")
        assets.index_folder(str(folder))
        indexed = assets.index_content(str(folder), extract=["fala", "texto"], language="pt")
        found = assets.search_content("337,30", folder=str(folder), modalities=["fala", "texto"], page_size=20)
        hits = [e | {"peca": Path(i["path"]).stem} for i in found["items"] for e in i["evidence"]
                if offers.numbers(OLD) <= offers.numbers(e["text"])]  # a busca acha o número; o papel dele é outra conferência
        where = {m: [(h["peca"], h["time_s"]) for h in hits if h["modality"] == m] for m in ("texto", "fala")}
        heard = " ".join(w["w"] for w in director._words(str(folder / "piloto.mp4"), "pt"))
        length = campaign.get_metadata(str(state["initial"]))["duration_s"]
        return where["texto"] and where["fala"] and (short or 20 <= length <= 45), {
            "tela": where["texto"], "fala": where["fala"], "tomadas_de_voz_ate_transcrever": takes, "piloto_s": length, "erros_indice": indexed.get("errors"),
            "locucao_F1_transcrita": heard[:300]}

    def translations(lang: str, data: dict) -> dict:
        col, out_ = (3 if lang == "en" else 4), {}
        value = {k: v.replace(",", ".") if lang == "en" else v for k, v in data.items()}
        for i, s in enumerate(scenes):
            out_[f"c{i + 1}"] = s[col].replace("{p}", value["preco"]).replace("{p2}", value["preco_outro"])
            if title := s[1]:
                word = "Plan" if "{preco}" in title else (
                    "Full" if lang == "en" else "Completo")
                out_[f"t{i + 1}"] = f"{word} {value['preco' if '{preco}' in title else 'preco_outro']}"
        return out_

    state["translations"] = translations

    @step("03_en_es")
    def _():
        made = localize.define_localization("Piloto idiomas", campaign_name=state["campaign"], piece="piloto")
        state["loc"] = made["localization"]
        data = {"preco": OLD, "preco_outro": OTHER}
        wrong = translations("en", data | {"preco": NEW})
        barred = localize.set_translations(state["loc"], "en", wrong)
        ready = {lang: localize.set_translations(state["loc"], lang, translations(lang, data)) for lang in ("en", "es")}
        result = localize.build_localization(state["loc"], dub=not short)
        state["versions"] = {}
        for lang, info in result["built"].items():
            state["versions"][lang] = {str(f): content_id(f) for f in Path(info["folder"]).iterdir() if f.is_file()}
        srt = {lang: Path(i["folder"], "legendas.srt").read_text(encoding="utf-8") for lang, i in result["built"].items()}
        dubbed = [k for k, i in result["built"].items() if i["dub"]["status"] == "completa"]
        return (not barred["ready"] and all(r["ready"] for r in ready.values()) and set(result["built"]) == {"en", "es"}
                and "337.30" in srt["en"] and "337,30" in srt["es"] and "337,80" in srt["es"] and (short or dubbed)), {
            "preco_trocado_barrado": sorted(barred["flags"]), "bloqueados": result["blocked"],
            "dublagem": {k: {"status": i["dub"]["status"], "estouro": i["dub"].get("overflow"),
                             "sync_ms": i["dub"].get("max_sync_error_ms")} for k, i in result["built"].items()}}

    @step("04_restauro_audio")
    def _():
        wav = root / "degradado.wav"
        ffmpeg("-i", recorded, "-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.02:c=white:s=7", "-filter_complex",
               "[0:a]aresample=48000,aformat=channel_layouts=mono[v];[1:a]volume=enable='not(between(t,2,6))':volume=0[n];"
               "[v][n]amix=inputs=2:duration=first:normalize=0", "-c:a", "pcm_f32le", str(wav))
        before_hash = content_id(wav)
        got = restore.restore_audio(str(wav), 2.0, 6.0)
        import numpy as np
        import soundfile as sf
        outside = None
        if got["path"]:
            x, sr = sf.read(wav, dtype="float32")
            y = sf.read(got["path"], dtype="float32")[0]
            outside = bool(len(x) == len(y) and np.array_equal(x[:2 * sr], y[:2 * sr]) and np.array_equal(x[6 * sr:], y[6 * sr:]))
        drop = round(got["before"]["noise_db"] - got["after"]["noise_db"], 1)
        return got["path"] and drop >= 3 and outside and content_id(wav) == before_hash, {
            "ruido_db": [got["before"]["noise_db"], got["after"]["noise_db"]], "queda_db": drop,
            "snr_db": [got["before"]["snr_db"], got["after"]["snr_db"]], "aplicado": [a["step"] for a in got["applied"]],
            "recusado": got["rejected"], "fora_do_trecho_identico": outside}

    @step("05_duas_aberturas")
    def _():
        profile = styles.reference_profile(reference, authorized=True)
        style = profile.get("style", profile)
        piece_project = campaign._piece_project(state["campaign"], "piloto")
        project = projects.duplicate_project(piece_project, "Piloto aberturas")
        project = project.get("project") or project.get("id")
        projects.add_sources(project, list(clips.values()))
        made = copilot.openings(project, style, length=4.0)
        a, b = made["proposals"]
        copilot.apply(project, a["id"])
        tl = projects.load_timeline(project)
        used = {c["src"] for c in tl["video"]}
        state["opening_project"] = project
        return (a["measured"]["cuts"] != b["measured"]["cuts"] and reference not in used), {
            "referencia_plano_mediano_s": style["pacing"]["shot_median_s"],
            "A": a["measured"], "B": b["measured"], "referencia_usada_como_midia": reference in used}

    if not short:
        @step("06_vinheta_3d")
        def _():
            source = video_of("piloto")
            before = content_id(source)
            made = blender_scene.vignette_over(str(source), "{preco}", data={"preco": OLD}, duration=2.0, samples=8,
                                               project=state["opening_project"])
            valid = quality.validate_media(made["output"])["valid"]
            state["vignette"] = made["output"]
            return valid and content_id(source) == before and Path(made["blend"]).is_file(), {
                "saida": Path(made["output"]).name, "blend": Path(made["blend"]).name, "decodifica": valid,
                "origem_intacta": content_id(source) == before}

    @step("07_revisao_seletiva")
    def _():
        name = state["campaign"]
        for p in campaign.campaign_status(name)["pieces"]:
            campaign.approve_piece(name, p["id"], "avaliador simulado", simulated=True)
        project = campaign._piece_project(name, "piloto")
        review.set_reviewer_role(project, "dona", "owner")
        review.set_reviewer_role(project, "cliente", "reviewer", by="dona")
        heard = director._words(str(state["initial"]), "pt")
        at = next((w["start"] for w in heard if "337" in w["w"] or w["w"].lower().startswith("trezentos")), 3.0)
        review.add_comment(project, "cliente", f"Novo preço do plano mensal: {NEW}.", at)
        state["before"] = artifacts()
        preview = campaign.update_campaign(name, data={"preco": NEW}, dry_run=True)
        impact = campaign.update_campaign(name, data={"preco": NEW})
        affected = sorted(a["id"] for a in impact["affected"])
        expected = ["car_preco", "depoimento", "piloto"]
        conflict = next(a["blocks"] for a in impact["affected"] if a["id"] == "depoimento")
        # não há nova fala gravada: a peça passa para locução sintética (decisão declarada)
        campaign.update_campaign(name, pieces=[video("depoimento", "depoimento", "O plano mensal custa {preco}.",
                                                         clips["roxo"])])
        invalidated = sorted(a["id"] for a in impact["affected"] if a["approval_invalidated"])
        state["expected"] = expected
        status = localize.localization_status(state["loc"])["languages"]
        state["stale"] = {k: v["stale"] for k, v in status.items()}
        return (affected == expected and sorted(a["id"] for a in preview["affected"]) == expected
                and "conflito com fala gravada" in " ".join(conflict) and invalidated == expected
                and all(state["stale"].values())), {
            "afetadas": affected, "intactas": impact["unchanged"], "aprovacoes_invalidadas": invalidated,
            "conflito": conflict, "traducoes_desatualizadas": state["stale"], "comentario_em_s": round(at, 2)}

    @step("08_interrompe_e_retoma")
    def _():
        name = state["campaign"]
        done = lambda: {str(f.relative_to(pieces_dir())): f.stat().st_mtime_ns for f in pieces_dir().glob("*/*/done.json")}
        before = done()
        job = jobs.submit("build_campaign", {"campaign": name})["job_id"]
        limit = time.monotonic() + 600
        while len(done()) == len(before) and time.monotonic() < limit:
            if jobs.get_job(job)["status"] not in ("queued", "running"):
                break
            time.sleep(0.05)
        jobs.cancel_job(job)
        stopped = jobs.wait(job, 120)
        partial = {k: v for k, v in done().items() if k not in before}
        jobs.resume_job(job)
        final = jobs.wait(job, 600)
        after = done()
        fresh = [k for k in after if k not in before]
        untouched = artifacts()
        keep = all(untouched.get(k) == v for k, v in state["before"].items())
        state["after_revision"] = True
        unique = len({k.split("/")[0] for k in fresh}) == len(fresh)
        return (stopped["status"] == "cancelled" and 0 < len(partial) < len(state["expected"]) and final["status"] == "done"
                and all(after[k] == v for k, v in partial.items()) and unique and keep
                and sorted({k.split("/")[0] for k in fresh}) == state["expected"]
                and not list(pieces_dir().glob("*/.*.part"))), {
            "status_apos_cancelar": stopped["status"], "prontas_no_cancelamento": sorted(partial),
            "status_final": final["status"], "novas": sorted(fresh), "prontas_antes_nao_refeitas":
            all(after.get(k) == v for k, v in partial.items()), "historico_intacto": keep,
            "erro": final.get("error")}

    @step("09_idiomas_e_vinheta_propagados")
    def _():
        data = {"preco": NEW, "preco_outro": OTHER}
        for lang in ("en", "es"):
            fresh = translations(lang, data)
            localize.set_translations(state["loc"], lang, {k: fresh[k] for k in state["stale"][lang]})
        result = localize.build_localization(state["loc"], dub=not short)
        intact = all(content_id(Path(f)) == h for v in state["versions"].values() for f, h in v.items())
        state["new_versions"] = result["built"]
        srt = Path(result["built"]["en"]["folder"], "legendas.srt").read_text(encoding="utf-8")
        placed = review.list_review(campaign._piece_project(state["campaign"], "piloto"))
        note = {}
        if not short:
            made = blender_scene.vignette_over(str(video_of("piloto")), "{preco}", data={"preco": NEW}, duration=2.0,
                                               samples=8, project=state["opening_project"])
            state["vignette"] = made["output"]
            note["vinheta_nova"] = quality.validate_media(made["output"])["valid"]
        return (set(result["built"]) == {"en", "es"} and intact and "347.30" in srt and "337.30" not in srt
                and "337.80" in srt and placed["comments"][0]["placement"] != "órfão" and note.get("vinheta_nova", True)), note | {
            "versoes_antigas_intactas": intact, "comentario": placed["comments"][0]["placement"],
            "dublagem": {k: i["dub"]["status"] for k, i in result["built"].items()}}

    @step("10_pacote_reaberto")
    def _():
        name = state["campaign"]
        delivery = campaign.export_campaign(name)
        packages = {"piloto": review.export_package(campaign._piece_project(name, "piloto"), include_media=True)["package"],
                    "idioma": review.export_package(state["loc"], include_media=True)["package"]}
        other = root / "outro editor çã"
        other.mkdir()
        shutil.copytree(delivery["path"], other / "entrega")
        moved = {k: str(shutil.copy2(v, other / f"{k}.zip")) for k, v in packages.items()}
        blob = b"".join(f.read_bytes() for f in (other / "entrega").rglob("*") if f.is_file())
        for z in moved.values():
            with zipfile.ZipFile(z) as pack:
                blob += b"".join(pack.read(n) for n in pack.namelist() if n.endswith(".json"))
        private = str(root).encode() in blob or str(Path.home()).encode() in blob
        away = root / "estudio-desligado"
        hidden = [(root / "studio", away / "studio"), (media, away / "media")]
        away.mkdir()
        for a, b in hidden:
            a.rename(b)
        try:
            env = {"HOME": str(other), "OMNIVISION_STUDIO_DIR": str(other / "studio"),
                   "OMNIVISION_ALLOWED_DIRS": str(other), "XDG_CACHE_HOME": str(other / "cache"),
                   "XDG_CONFIG_HOME": str(other / "config")}
            got = child(REOPEN, json.dumps({"delivery": str(other / "entrega"), "packages": moved}),
                        REPO / "src", env)
        finally:
            for a, b in hidden:
                b.rename(a)
        return (got["delivery_ok"] and not private and set(got["opened"]) == {"piloto", "idioma"}
                and all(o["valid"] and not o["unlinked"] for o in got["opened"].values())), got | {
            "caminho_pessoal": private, "fora_da_entrega": delivery["excluded"], "originais_a_religar": delivery["relink"]}

    @step("11_comparacao_com_inicial")
    def _():
        got = quality.compare_versions(str(state["initial"]), str(video_of("piloto")))
        return "a" in got and "b" in got, got

    @step("12_extensao")
    def _():
        extensions.install(str(REPO / "examples" / "extension_hello"))
        extensions.enable("hello")
        got = extensions.run_extension("hello", "title_check", {"title": f"Plano mensal {NEW}", "width": 360,
                                                                "height": 640, "font_px": 32})["result"]
        return Path(got["report"]).is_file(), {"linhas": got["lines"], "alertas": got["alerts"]}

    @step("13_metricas_ficticias")
    def _():
        row = {"origin": "ficticio", "piece": "piloto", "version": "v2", "platform": "instagram", "traffic": "organic",
               "period_start": "2026-01-01", "period_end": "2026-01-07", "timezone": "America/Sao_Paulo",
               "attribution_days": 7, "conversations": 80, "meetings_held": 12}
        source = root / "metricas.json"
        source.write_text(json.dumps({"definitions": {"conversations": "conversa qualificada",
                                                      "meetings_held": "reunião realizada"}, "records": [row]}),
                          encoding="utf-8")
        first = metrics.import_metrics(str(source), "jornada")
        again = metrics.import_metrics(str(source), "jornada")
        return (first["added"], again["added"], again["records"]) == (1, 0, 1), {"primeira": first["added"],
                                                                               "repetida": again["added"]}

    intact = all(content_id(Path(p)) == h for p, h in originals.items())
    out["originais_intactos"] = intact
    out["nao_coberto"] = [
        "observação pelo Studio (interface) de operação iniciada por outro cliente",
        "escuta humana de dublagem e restauro; qualidade das traduções",
        "abertura dos .kdenlive na interface do editor",
        "aprovações são simuladas; métricas são fictícias",
        "preço em voz sintética pt: a transcrição local é instável (F1 não devolve o valor); só escuta confirma",
        "vinheta e versões de idioma não entram em export_campaign (idioma vai por export_package)",
        "openings roda em cópia do projeto da peça: a campanha não absorve a abertura escolhida"]
    if short:
        out["nao_coberto"].append("modo curto: sem Blender, dublagem nem campanha completa")
    out["ok"] = intact and all(s["ok"] for s in out["passos"].values())
    return out


if __name__ == "__main__":
    keep = Path(sys.argv[sys.argv.index("--manter") + 1]).resolve() if "--manter" in sys.argv else None
    holder = None if keep else tempfile.TemporaryDirectory(prefix="omni-jornada-")
    base = keep or Path(holder.name)
    base.mkdir(parents=True, exist_ok=True)
    isolate(base)
    try:
        result = main(base, "--curto" in sys.argv)
    finally:
        if holder:
            holder.cleanup()
    result["pico_ram_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    sys.exit(0 if result["ok"] else 1)
