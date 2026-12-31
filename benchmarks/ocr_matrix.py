"""Matriz de leitura de texto na tela, com mídia sintética e verdade conhecida.

Cada caso tem textos com início e fim. Mede precisão, recall, atraso do início e cobertura do tempo em que o texto ficou
na tela. Uso: `python benchmarks/ocr_matrix.py [--only caso ...] [--out arquivo.json]`. Não prova nada sobre vídeo real.
"""

import argparse
import inspect
import json
import resource
import subprocess
import tempfile
import time
import unicodedata
from pathlib import Path

from omnivision import ocr

FONT = subprocess.run(["fc-match", "-f", "%{file}", "DejaVu Sans:bold"], capture_output=True, text=True, encoding="utf-8").stdout
FLAT, MOVING = "color=c=0x204060:s={s}:r=30:d=6", "gradients=s={s}:r=30:d=6:speed=0.15:seed=7:n=6"
V, H = "720x1280", "1280x720"
# nome: (tamanho, fundo, [(texto, início, fim, opções do drawtext)], filtro final)
BIG = "fontsize=64:fontcolor=white:borderw=4:x=(w-tw)/2:y=h*0.45"
CASES: dict[str, tuple[str, str, list[tuple[str, float, float, str]], str]] = {
    "vertical": (V, FLAT, [("OFERTA DA SEMANA", 0, 3, BIG), ("FALE COM A LOJA", 3, 6, BIG)], ""),
    "horizontal": (H, FLAT, [("OFERTA DA SEMANA", 0, 3, BIG), ("FALE COM A LOJA", 3, 6, BIG)], ""),
    "curto_0.5s": (H, FLAT, [("AVISO RAPIDO", 2.2, 2.7, BIG)], ""),
    "curto_0.25s": (H, FLAT, [("PISCOU AQUI", 3.3, 3.55, BIG)], ""),
    "pequeno": (H, FLAT, [("Consulte as condições no site", 0, 6, "fontsize=20:fontcolor=white:x=40:y=h-50")], ""),
    "fundo_movimento": (H, MOVING, [("PLANO MENSAL", 0, 6, BIG)], ""),
    "contraste_baixo": (H, FLAT, [("PROMOÇÃO DE VERÃO", 0, 6, "fontsize=64:fontcolor=0x406080:x=(w-tw)/2:y=h*0.45")], ""),
    "legenda_animada": (V, FLAT, [(w, i * 0.8, i * 0.8 + 0.8, f"fontsize='56+16*sin(6*(t-{i * 0.8}))':fontcolor=yellow:borderw=5:x=(w-tw)/2:y=h*0.7")
                                  for i, w in enumerate(("HOJE VOCE", "APRENDE A", "EDITAR SEU", "PRIMEIRO", "VIDEO CURTO"))], ""),
    "dinheiro": (V, FLAT, [("R$ 1.299,90", 0, 2, BIG), ("R$ 49,90", 2, 4, BIG), ("12x de R$ 9,99", 4, 6, BIG)], ""),
    "acentos": (H, FLAT, [("AÇÃO, PÃO E MAÇÃ", 0, 3, BIG), ("VOCÊ É NOSSO FÃ", 3, 6, BIG)], ""),
    "parcialmente_oculto": (H, FLAT, [("GARANTIA TOTAL", 0, 6, BIG)], "drawbox=x=0:y=ih*0.45+48:w=iw:h=60:color=0x204060:t=fill"),
    "fps_variavel": (H, FLAT, [("CHAMADA UM", 0, 3, BIG), ("CHAMADA DOIS", 3, 6, BIG)], "select='lt(t,3)+not(mod(n,4))'"),
    "transicao_rapida": (H, FLAT, [(f"CENA {w}", i, i + 1, BIG) for i, w in enumerate(("AZUL", "VERDE", "ROSA", "CINZA", "PRETA", "CLARA"))], "hue=h=60*floor(t)"),
    "sobreposicao": (H, MOVING, [("TITULO GRANDE", 0, 6, BIG), ("Rodapé com contato", 1, 5, "fontsize=30:fontcolor=white:box=1:boxcolor=black@0.6:x=40:y=h-70")], ""),
    "sem_texto": (H, "mandelbrot=s={s}:r=30", [], ""),
}


def build(path: Path, case: tuple) -> None:
    size, background, texts, last = case
    draw = [f"drawtext=expansion=none:fontfile={FONT}:text='{t.replace(':', chr(92) + ':').replace(',', chr(92) + ',')}':{o}:enable='between(t,{a},{b}-0.01)'"
            for t, a, b, o in texts]
    chain = ",".join([*draw, *([last] if last else [])]) or "null"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i", background.format(s=size), "-t", "6", "-vf", chain,
                    "-fps_mode", "vfr", "-pix_fmt", "yuv420p", str(path)], check=True)


def norm(text: str) -> str:
    """Acentos contam: "ACAO" não é "AÇÃO"."""
    return "".join(c for c in unicodedata.normalize("NFC", text.upper()) if c.isalnum() or c in "$,")


def measure(name: str, path: Path) -> dict:
    truth = [(norm(t), a, b) for t, a, b, _ in CASES[name][2]]
    options = {"short_messages": True} if EXPERIMENTAL else {}
    began = time.monotonic()
    found = ocr.extract_text_timeline(str(path), **options)["texts"]
    seconds = time.monotonic() - began
    hit, lag, cover, used = 0, [], [], set()
    for text, a, b in truth:
        rows = [(i, f) for i, f in enumerate(found) if norm(f["text"]) == text and f["start"] < b and f["end"] >= a - 0.05]
        used |= {i for i, _ in rows}
        if rows:
            hit += 1
            start, end = min(f["start"] for _, f in rows), max(f["end"] for _, f in rows)
            lag.append(max(0.0, start - a))
            cover.append(max(0.0, min(end, b) - max(start, a)) / (b - a))
    wrong = [f["text"] for i, f in enumerate(found) if i not in used]
    return {"textos": len(truth), "achados": hit, "falsos_negativos": len(truth) - hit, "falsos_positivos": len(wrong), "errados": wrong[:6],
            "atraso_max_s": round(max(lag), 2) if lag else None, "cobertura": round(sum(cover) / len(cover), 2) if cover else None,
            "segundos": round(seconds, 1)}


EXPERIMENTAL = False

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="+", choices=list(CASES))
    ap.add_argument("--experimental", action="store_true", help="liga short_messages quando a versão testada tem a opção")
    ap.add_argument("--out")
    args = ap.parse_args()
    EXPERIMENTAL = args.experimental and "short_messages" in inspect.signature(ocr.extract_text_timeline).parameters
    rows = {}
    ocr.engine()
    with tempfile.TemporaryDirectory(prefix="omnivision-ocr-") as tmp:
        for name in args.only or CASES:
            clip = Path(tmp) / f"{name}.mp4"
            build(clip, CASES[name])
            rows[name] = measure(name, clip)
    total = {k: sum(r[k] for r in rows.values()) for k in ("textos", "achados", "falsos_negativos", "falsos_positivos")}
    tp, fp = total["achados"], total["falsos_positivos"]
    result = {"experimental": EXPERIMENTAL, "casos": rows, "total": total | {
        "precisao": round(tp / (tp + fp), 3) if tp + fp else None, "recall": round(tp / total["textos"], 3) if total["textos"] else None,
        "segundos": round(sum(r["segundos"] for r in rows.values()), 1),
        "ram_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)}}
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
