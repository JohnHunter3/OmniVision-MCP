"""Recuperação (top 1 e top 3) e custo de indexação da biblioteca, em um acervo sintético anotado.

Fala sintetizada pelo espeak-ng e texto desenhado nos quadros, lidos pelos modelos locais de transcrição e OCR.
Tudo fica numa pasta temporária, apagada no fim. Objetos não são medidos: figuras sintéticas não são detectáveis.
Uso: PYTHONPATH=src python benchmarks/library_search.py
"""

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

# (nome, cor do fundo em BGR, texto na tela, fala). O nome do arquivo não revela o conteúdo.
CLIPS = [
    ("c01", (30, 30, 30), "PROMOÇÃO DE VERÃO", "Hoje vamos falar sobre o mercado de imóveis na cidade."),
    ("c02", (200, 120, 30), "APARTAMENTO À VENDA", "A cozinha foi reformada no mês passado."),
    ("c03", (40, 140, 40), "RECEITA DE BOLO", "Misture a farinha com os ovos e o leite."),
    ("c04", (20, 20, 180), "OFICINA MECÂNICA", "O motor do carro precisa de óleo novo."),
    ("c05", (150, 150, 150), "AULA DE VIOLÃO", "Primeiro afinamos as cordas do instrumento."),
    ("c06", (90, 40, 90), "ACADEMIA ABERTA", "O treino de pernas começa com agachamento."),
    ("c07", (30, 90, 160), "FEIRA DE LIVROS", "Os autores autografam na parte da tarde."),
    ("c08", (120, 120, 20), "PASSEIO DE BARCO", "O rio está calmo e a água muito limpa."),
    ("c09", (60, 60, 60), "CONSULTA VETERINÁRIA", "O cachorro tomou a vacina sem reclamar."),
    ("c10", (180, 180, 80), "HORTA CASEIRA", "Regue os tomates sempre pela manhã."),
]
# (consulta, arquivo esperado ou None quando não há resposta, modalidade)
QUESTIONS = [
    ("mercado de imóveis", "c01", "fala"), ("promoção de verão", "c01", "texto"), ("cozinha reformada", "c02", "fala"),
    ("apartamento venda", "c02", "texto"), ("farinha e ovos", "c03", "fala"), ("receita de bolo", "c03", "texto"),
    ("motor do carro", "c04", "fala"), ("oficina mecânica", "c04", "texto"), ("afinar cordas", "c05", "fala"),
    ("aula de violão", "c05", "texto"), ("treino de pernas", "c06", "fala"), ("academia aberta", "c06", "texto"),
    ("autores autografam", "c07", "fala"), ("feira de livros", "c07", "texto"), ("rio calmo", "c08", "fala"),
    ("passeio de barco", "c08", "texto"), ("vacina do cachorro", "c09", "fala"), ("consulta veterinária", "c09", "texto"),
    ("regar tomates", "c10", "fala"), ("horta caseira", "c10", "texto"), ("onde falam de agachamento", "c06", "fala"),
    ("instrumento violão", "c05", "fala+texto"),
    ("foguete espacial", None, "negativa"), ("casamento na igreja", None, "negativa"), ("neve na montanha", None, "negativa"),
    ("receita de lasanha", None, "distração"), ("aula de piano", None, "distração"), ("passeio de avião", None, "distração"),
    ("vacina do gato", None, "distração"), ("venda de moto", None, "distração"),
]
SECONDS = 8


def make(folder: Path, name: str, color: tuple, screen: str, speech: str) -> None:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    img = Image.fromarray(np.full((360, 640, 3), color[::-1], np.uint8))
    font = ImageFont.truetype(subprocess.check_output(["fc-match", "-f", "%{file}", "sans:bold"], text=True, encoding="utf-8"), 40)
    ImageDraw.Draw(img).text((320, 180), screen, font=font, anchor="mm", fill="white", stroke_width=2, stroke_fill="black")
    img.save(folder / f"{name}.png")
    wav = folder / f"{name}.wav"
    subprocess.run(["espeak-ng", "-v", "pt-br", "-s", "140", "-w", str(wav), speech], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", "10", "-i", str(folder / f"{name}.png"), "-i",
                    str(wav), "-af", "apad", "-t", str(SECONDS), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(folder / f"{name}.mp4")], check=True)
    wav.unlink()
    (folder / f"{name}.png").unlink()


def score(search) -> dict:
    top1 = top3 = positives = false_any = false_full = negatives = 0
    missed = []
    for query, expected, _ in QUESTIONS:
        found = search(query)
        names = [Path(i["path"]).stem for i in found]
        if expected:
            positives += 1
            top1 += names[:1] == [expected]
            top3 += expected in names[:3]
            if names[:1] != [expected]:
                missed.append(query)
        else:
            negatives += 1
            false_any += bool(found)
            false_full += any(i.get("match", "completo") == "completo" for i in found)
    return {"top1": f"{top1}/{positives}", "top3": f"{top3}/{positives}", "negativas_com_algum_resultado": f"{false_any}/{negatives}",
            "negativas_com_resultado_completo": f"{false_full}/{negatives}", "erradas_no_top1": missed}


def clock(fn):
    start = time.perf_counter()
    result = fn()
    return result, round(time.perf_counter() - start, 3)


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="omni-lib-"))
    try:
        models = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "omnivision/models"
        (root / "data/omnivision").mkdir(parents=True)
        if models.is_dir():
            (root / "data/omnivision/models").symlink_to(models)
        for var, sub in (("XDG_CACHE_HOME", "cache"), ("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config"),
                         ("OMNIVISION_STUDIO_DIR", "studio")):
            os.environ[var] = str(root / sub)
        os.environ["OMNIVISION_ALLOWED_DIRS"] = str(root)
        from omnivision import assets, store

        folders = [root / "fonte_a", root / "fonte_b"]
        for folder in folders:
            folder.mkdir()
        for i, clip in enumerate(CLIPS):
            make(folders[i % 2], *clip)
        _, first = clock(lambda: [assets.index_folder(str(f)) for f in folders])
        extracted, extraction = clock(lambda: assets.index_content(extract=["fala", "texto"], language="pt"))
        _, again = clock(lambda: [assets.index_folder(str(f)) for f in folders])
        incremental, sync = clock(assets.index_content)
        with store.db() as con:
            text = con.execute("SELECT COALESCE(SUM(LENGTH(CAST(text AS BLOB))), 0) FROM segments").fetchone()[0]
            vectors = con.execute("SELECT COALESCE(SUM(LENGTH(vector)), 0) FROM assets").fetchone()[0]
        _, queries = clock(lambda: [assets.search_content(q) for q, _, _ in QUESTIONS])
        print(json.dumps({
            "arquivos": len(CLIPS), "video_s": len(CLIPS) * SECONDS, "perguntas": len(QUESTIONS),
            "indice_inicial_s": first, "extracao_fala_texto_s": extraction, "segunda_passagem_s": again,
            "sincronizacao_sem_mudanca_s": sync, "atualizados_sem_mudanca": incremental["updated"],
            "falhas_extracao": extracted["failed"], "trechos": extracted["segments"],
            "texto_extraido_bytes": text, "vetores_bytes": vectors,
            "consulta_media_ms": round(1000 * queries / len(QUESTIONS), 1),
            "conteudo": score(lambda q: assets.search_content(q)["items"]),
            "search_assets_2_0": score(lambda q: assets.search_assets(q)["items"]),
        }, ensure_ascii=False, indent=1))
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
