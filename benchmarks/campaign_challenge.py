"""Desafio de campanha (PLANO-MESTRE 3.0): escalas A, C e B, com mídia sintética e estúdio temporário.

Critérios fixados antes da medição:
A  uma peça em vídeo legendada e um carrossel; duas propostas de abertura; substituir trecho, corrigir legenda e
   restaurar; pacote reaberto em pasta nova; original com o mesmo hash.
B  5 vídeos curtos e 3 carrosséis, todos tecnicamente válidos.
C  novo preço e um clipe alterado: só as peças dependentes são refeitas (as outras com o mesmo arquivo); fala
   gravada com o preço antigo (transcrita; declarada só se a transcrição errar) bloqueia; com a locução sintética a peça
   é concluída e o preço antigo não aparece em legendas, OCR dos slides, transcrição do áudio nem textos do pacote.

Uso: PYTHONPATH=src python benchmarks/campaign_challenge.py [--sem-b]
"""

from __future__ import annotations

import json
import os
import resource
import shutil
import sys
import tempfile
import time
from pathlib import Path

OLD, NEW = "R$ 49,90", "R$ 79,90"


def isolate(root: Path) -> None:
    real = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "omnivision/models"
    (root / "data/omnivision").mkdir(parents=True)
    if real.is_dir():
        (root / "data/omnivision/models").symlink_to(real)
    for var, sub in (("XDG_CACHE_HOME", "cache"), ("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config")):
        os.environ[var] = str(root / sub)
    os.environ["OMNIVISION_STUDIO_DIR"] = str(root / "studio")
    os.environ["OMNIVISION_ALLOWED_DIRS"] = str(root)


def main(root: Path, full: bool) -> dict:
    from omnivision import assets, campaign, director, ocr, projects, transcribe, voice
    from omnivision.core import content_id, run, tool

    out: dict = {"criterios": {}, "tempos_s": {}, "medidas": {}}
    crit, clock = out["criterios"], out["tempos_s"]

    def timed(key, fn, *a, **k):
        start = time.monotonic()
        value = fn(*a, **k)
        clock[key] = round(time.monotonic() - start, 1)
        return value

    media = root / "material autorizado"
    media.mkdir()

    def clip(name: str, seconds: float, color: str) -> str:
        path = media / f"{name}.mp4"
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
             f"testsrc2=s=360x640:r=24:d={seconds},drawbox=color={color}@0.6:t=fill", "-pix_fmt", "yuv420p", str(path)])
        return str(path)

    said = voice.narrate(f"Veja aqui na prática, o plano custa {OLD}. Isso importa porque o valor é mensal.", voice="F1")
    recorded = str(media / "gravação.mp4")
    run([tool("ffmpeg"), "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=c=0x223344:s=360x640:r=24",
         "-i", said["path"], "-shortest", "-pix_fmt", "yuv420p", recorded])
    shared, forbidden_clip = clip("demonstração", 14, "blue"), clip("bastidores", 14, "red")
    sources = [recorded, shared, forbidden_clip]
    assets.declare_rights(str(media), ["edicao", "publicacao"])
    assets.declare_rights(forbidden_clip, ["edicao"])  # o item que não pode ser exportado
    hashes = {s: content_id(Path(s)) for s in sources}

    brand = {"palette": ["#101828", "#FFD400", "#FFFFFF"], "pronunciation": {"OmniLoja": "ómini loja"},
             "forbidden": ["grátis"]}

    def video(pid, role, text, source="color:#14213D", **scene):
        return {"id": pid, "kind": "video", "role": role, "scenes": [{"text": text, "source": source, **scene}]}

    def carousel(pid, argument, slides):
        return {"id": pid, "kind": "carousel", "argument": argument, "slides": slides}

    # ------------------------------------------------------------------ A: uma unidade vertical
    brief = director.create_brief("reels de 8 s para vender o plano da OmniLoja", cta="Peça hoje")["brief"]
    proposals = timed("A_propostas", director.propose_cuts, [recorded], brief, "pt")
    pieces = [video("piloto", "gancho", "Na OmniLoja o plano sai por {preco}.", shared),
              carousel("guia", "preço", [{"title": "Plano", "text": "Por {preco}"}, "Peça hoje"])]
    name = campaign.define_campaign("Piloto A", {"preco": OLD}, pieces, brand, sources)["campaign"]
    plan = campaign.plan_campaign(name)
    first = timed("A_construir", campaign.build_campaign, name)
    original_fp = {p["id"]: p["fingerprint"] for p in campaign.campaign_status(name)["pieces"]}
    project = campaign._piece_project(name, "piloto")
    replaced = [dict(pieces[0], scenes=[dict(pieces[0]["scenes"][0], **{"in": 3.0})])]
    campaign.update_campaign(name, pieces=replaced)
    a_sub = timed("A_substituir_trecho", campaign.build_campaign, name)
    fixed = [dict(replaced[0], scenes=[dict(replaced[0]["scenes"][0], caption="Na OmniLoja: plano por {preco}.")])]
    campaign.update_campaign(name, pieces=fixed)
    a_cap = timed("A_corrigir_legenda", campaign.build_campaign, name)
    projects.restore_version(project, 1)
    campaign.update_campaign(name, pieces=[pieces[0]])
    a_back = timed("A_restaurar", campaign.build_campaign, name)
    package = timed("A_exportar", campaign.export_campaign, name)
    moved = root / "reaberto çã é" / "A"
    shutil.copytree(package["path"], moved)
    checked = campaign.verify_campaign_package(str(moved))
    crit["A"] = bool(proposals["materially_different"] is not None and len(proposals["proposals"]) == 2
                     and plan["build"] == 2 and len(first["built"]) == 2 and a_sub["built"] == a_cap["built"] == ["piloto"]
                     and a_back["reused"] == ["piloto", "guia"] and checked["ok"]
                     and {p["id"]: p["fingerprint"] for p in campaign.campaign_status(name)["pieces"]} == original_fp
                     and all(content_id(Path(s)) == h for s, h in hashes.items()))
    out["medidas"]["A"] = {"pecas": 2, "arquivos_pacote": checked["files"], "propostas_diferentes": proposals["materially_different"]}
    if not full:
        return out

    # ------------------------------------------------------------------ B: campanha completa
    pieces = [
        video("gancho", "gancho", "Quanto custa? Só {preco} na OmniLoja.", title="{preco}"),
        video("demo", "demonstração", "Veja como funciona na prática.", shared),
        video("prova", "objeção", "Sem letra miúda, o valor é mensal.", shared, **{"in": 5.0}),
        video("bastidor", "bastidores", "Por dentro da nossa loja.", forbidden_clip),
        {"id": "depoimento", "kind": "video", "role": "depoimento",
         "scenes": [{"text": "O plano custa {preco}.", "source": recorded, "speech": True}]},
        carousel("car_preco", "preço", [{"title": "Plano mensal", "text": "{preco}"}, "Peça hoje"]),
        carousel("car_uso", "uso", ["Escolha o plano", "Ative em um dia", "Peça hoje"]),
        carousel("car_duvidas", "dúvidas", [{"title": "Tem taxa?", "text": "Não há taxa extra"}, "Pergunte à loja"]),
    ]
    name = campaign.define_campaign("Campanha B", {"preco": OLD}, pieces, brand, sources)["campaign"]
    first = timed("B_construir_8", campaign.build_campaign, name)
    # A transcrição é local e pode errar (e a fala sintética muda a cada execução): o bloqueio indevido é
    # registrado e desfeito como faria a pessoa, declarando em `says` o que ouviu.
    false_block = first["blocked"].get("depoimento")
    if false_block:
        confirmed = dict(pieces[4], scenes=[dict(pieces[4]["scenes"][0], says={"preco": OLD})])
        campaign.update_campaign(name, pieces=[confirmed])
        first["built"] += campaign.build_campaign(name, ["depoimento"])["built"]
    state = {p["id"]: p for p in campaign.campaign_status(name)["pieces"]}
    crit["B"] = bool(len(first["built"]) == 8 and all(p["status"] == "pronta" and p["technical"]["ok"] for p in state.values()))
    out["medidas"]["B"] = {"bloqueio_indevido_da_transcricao": false_block, "bloqueios": {k: v["blocks"] for k, v in state.items() if v["blocks"]}, "falhas": first["failed"]}
    for pid in (k for k, v in state.items() if v["status"] == "pronta"):
        campaign.approve_piece(name, pid, "avaliador simulado", simulated=True)

    # ------------------------------------------------------------------ C: revisão transversal
    studio = projects.folder(name) / "pieces"

    def renders():
        return {str(f.relative_to(studio)): (content_id(f), f.stat().st_mtime_ns)
                for f in studio.glob("*/*/*") if f.suffix in (".mp4", ".png")}

    before = renders()
    preview = campaign.update_campaign(name, data={"preco": NEW}, dry_run=True)
    clip("demonstração", 14, "green")  # o usuário troca o clipe usado em duas peças
    impact = campaign.update_campaign(name, data={"preco": NEW})
    plan = campaign.plan_campaign(name)
    second = timed("C_reconstruir", campaign.build_campaign, name)
    after = renders()
    affected = sorted(a["id"] for a in impact["affected"])
    untouched_ok = all(after.get(k) == v for k, v in before.items())  # histórico e não afetadas intactos
    planned = sorted(p["id"] for p in plan["pieces"] if p["action"] == "construir")  # antes de executar
    crit["C_dependencias"] = bool(affected == ["car_preco", "depoimento", "gancho"]  # o clipe trocado aparece no plano
                                  and planned == ["car_preco", "demo", "gancho", "prova"]
                                  and sorted(a["id"] for a in preview["affected"]) == ["car_preco", "depoimento", "gancho"]
                                  and sorted(second["built"]) == ["car_preco", "demo", "gancho", "prova"]
                                  and sorted(second["reused"]) == ["bastidor", "car_duvidas", "car_uso"] and untouched_ok)
    crit["C_fala_bloqueia"] = "conflito com fala gravada" in " ".join(second["blocked"].get("depoimento", []))
    out["medidas"]["C"] = {"afetadas_pelo_dado": affected, "planejadas": planned, "reconstruidas": second["built"], "reaproveitadas": second["reused"],
                           "bloqueio": second["blocked"].get("depoimento"),
                           "bloqueio_por": "declaração" if false_block else "transcrição", "estimativa_s": plan["estimate_s"],
                           "aprovacoes_invalidadas": sum(a["approval_invalidated"] for a in impact["affected"])}

    fixed = video("depoimento", "depoimento", "O plano custa {preco}.")
    campaign.update_campaign(name, pieces=[fixed])
    third = timed("C_locucao_sintetica", campaign.build_campaign, name)
    package = timed("C_exportar", campaign.export_campaign, name)
    moved = root / "reaberto çã é" / "campanha"
    shutil.copytree(package["path"], moved)
    checked = timed("C_reabrir", campaign.verify_campaign_package, str(moved))
    texts = " ".join(f.read_text(errors="replace", encoding="utf-8") for f in (moved / "pecas").rglob("*")
                     if f.suffix in (".srt", ".svg", ".kdenlive"))
    heard = " ".join(transcribe.transcribe(str(f), language="pt")["text"] for f in sorted(moved.glob("pecas/*/video.mp4")))
    read = " ".join(json.dumps(ocr.extract_text(str(f)), ensure_ascii=False) for f in sorted(moved.glob("pecas/car_preco/*.png")))
    crit["C_conclusao"] = bool(third["built"] == ["depoimento"] and checked["ok"]
                               and package["excluded"].keys() == {"bastidor"})
    crit["C_preco_antigo_ausente"] = bool("49,90" not in texts + heard + read and "79,90" in texts and "79,90" in read)
    crit["sem_caminho_pessoal"] = not any(str(root).encode() in f.read_bytes() or str(Path.home()).encode() in f.read_bytes()
                                          for f in moved.rglob("*") if f.is_file())
    crit["originais_intactos"] = all(content_id(Path(s)) == hashes[s] for s in (recorded, forbidden_clip))
    out["medidas"]["C"] |= {"arquivos_pacote": checked["files"], "religar": package["relink"],
                            "fora_do_pacote": package["excluded"], "preco_novo_na_transcricao": "79,90" in heard,
                            "pacote_mb": round(sum(f.stat().st_size for f in moved.rglob("*") if f.is_file()) / 1e6, 2)}
    return out


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="omni-campanha-") as tmp:
        isolate(Path(tmp))
        result = main(Path(tmp), "--sem-b" not in sys.argv)
    result["medidas"]["pico_ram_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    result["ok"] = all(result["criterios"].values())
    print(json.dumps(result, ensure_ascii=False, indent=1))
    sys.exit(0 if result["ok"] else 1)
