"""OCR (PP-OCRv5 latino) com linha do tempo de textos deduplicada."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from . import models
from .core import cached, config, current_job, heavy_slot, log, safe_path
from .media import get_metadata, iter_frames, load_frame
from .video import detect_scenes

PATTERNS = {
    "valor_monetario": r"(R\$|US\$|€)\s*\d[\d.]*(,\d{2})?|\b\d+x\s*(de\s*)?R?\$?\s*\d",
    "data": r"\b\d{1,2}/\d{1,2}(/\d{2,4})?\b|\b\d{1,2}\s+de\s+(janeiro|fevereiro|março|abril|maio|junho|"
            r"julho|agosto|setembro|outubro|novembro|dezembro)\b",
    "percentual": r"\d+([.,]\d+)?\s*%",
    "telefone": r"\(?\d{2}\)?\s?9?\d{4}-?\d{4}",
    "endereco_web": r"(https?://|www\.)\S+|\b[\w-]+\.(com|com\.br|br|net|org)\b|@\w{3,}",
    "chamada_para_acao": r"\b(compre|clique|acesse|garanta|aproveite|baixe|siga|inscreva|assine|chame|"
                         r"saiba mais|confira|peça|ligue|agende|reserve|link na bio|arraste|comente|"
                         r"compartilhe|buy|shop now|subscribe|follow|download|sign up|learn more)\b",
}


def tags_for(text: str) -> list[str]:
    return [name for name, rx in PATTERNS.items() if re.search(rx, text, re.I)]


def latin_model() -> Path | None:
    """O modelo instalado por `omnivision models install ocr-latin` ou o que versões anteriores deixaram no pacote."""
    import rapidocr
    packaged = Path(rapidocr.__file__).parent / "models" / models.CATALOG["ocr-latin"][1]
    return models.path_of("ocr-latin") or (packaged if packaged.is_file() else None)


@lru_cache(maxsize=1)
def engine():
    """Nunca baixa nada: sem o modelo latino, usa o que vem dentro do rapidocr."""
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR
    params = {"Global.log_level": "critical", "EngineConfig.onnxruntime.intra_op_num_threads": config().threads}
    if found := latin_model():
        params |= {"Rec.lang_type": LangRec.LATIN, "Rec.ocr_version": OCRVersion.PPOCRV5,
                   "Rec.model_type": ModelType.MOBILE, "Rec.model_path": str(found)}
    else:
        log().warning("modelo ocr-latin ausente: usando o OCR embutido. Rode: omnivision models install ocr-latin")
    e = RapidOCR(params=params)
    e(np.full((64, 64, 3), 255, np.uint8))  # o detector só carrega no primeiro uso
    return e


# letras com o mesmo desenho nas duas caixas: no começo de palavra toda em maiúsculas o modelo às vezes lê "sÓ HOJE"
_SAME_SHAPE = re.compile(r"(?<!\w)[scovwxz](?=[^\W\d_a-zà-öø-ÿ]+(?!\w))")


# "H0JE": zero cercado de maiúsculas numa palavra sem outro algarismo é a letra O. Códigos ("A0B1", "X200") ficam como estão
_ZERO = re.compile(r"(?<!\w)(?=[^\W\da-zà-öø-ÿ_]*0)(?:[^\W\da-zà-öø-ÿ_]|0){4,}(?!\w)")


def _case(text: str) -> str:
    text = _ZERO.sub(lambda m: re.sub(r"(?<=[^\W\d_])0(?=[^\W\d_])", "O", m[0]), text)
    return _SAME_SHAPE.sub(lambda m: m[0].upper(), text)


def read_image(img: np.ndarray, min_score: float = 0.6, fast: bool = False) -> list[dict]:
    """Textos de uma imagem com caixa normalizada [x, y, largura, altura] (0-1).

    fast: localiza o texto em até 1120 px (metade do tempo; a leitura continua na resolução original)."""
    e = engine()
    small = fast and min(img.shape[:2]) > 600 and max(img.shape[:2]) > 1120
    e.text_det.limit_type, e.text_det.limit_side_len = ("max", 1120) if small else ("min", 736)
    res = e(img)
    if res.txts is None:
        return []
    h, w = img.shape[:2]
    out = []
    for box, text, score in zip(res.boxes, res.txts, res.scores):
        if score < min_score or not any(c.isalnum() for c in text):
            continue
        x0, y0 = box.min(axis=0)
        x1, y1 = box.max(axis=0)
        out.append({"text": _case(text.strip()), "confidence": round(float(score), 3),
                    "bbox": [round(float(v), 4) for v in (x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h)]})
    return out


def extract_text(path: str, time_s: float = 0.0) -> dict:
    img, t = load_frame(path, time_s, 1600)
    with heavy_slot():
        items = read_image(img)
    for it in items:
        it["tags"] = tags_for(it["text"])
    return {"time_s": t, "items": items}


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return re.sub(r"[^a-z0-9$%]", "", text)


def _same(a: dict, b: dict) -> bool:
    x, y = _norm(a["text"]), _norm(b["text"])
    if not x or not y:
        return False
    near = abs(a["bbox"][1] - b["bbox"][1]) < 0.08 and abs(a["bbox"][0] - b["bbox"][0]) < 0.25
    # textos com números diferentes são informações diferentes (preço, contagem)
    if re.findall(r"\d+", x) != re.findall(r"\d+", y):
        return False
    return SequenceMatcher(None, x, y).ratio() >= (0.8 if near else 0.95)


ADAPTIVE_LIMIT_S = 900.0  # acima disso, comparar 10 quadros por segundo custaria mais que ajuda


def extract_text_timeline(path: str, interval: float = 1.0, max_frames: int = 120,
                          start: float = 0.0, end: float | None = None) -> dict:
    p = safe_path(path)

    def compute(_a: Path) -> dict:
        meta = get_metadata(str(p))
        if meta["type"] == "image":
            r = extract_text(str(p))
            return {"texts": [i | {"start": 0.0, "end": 0.0, "source_frame_s": 0.0} for i in r["items"]],
                    "frames_read": 1}
        duration = meta.get("duration_s", 0.0)
        stop = min(end if end is not None else duration, duration)
        scenes = detect_scenes(str(p), start=start, end=end)["scenes"]
        step = max(interval, (stop - start) / max_frames)
        times = {round(float(t), 3) for t in np.arange(start, stop, step)}
        times |= {s["key_time"] for s in scenes}
        times = sorted(times)[: max_frames + len(scenes)]
        if stop - start > step:
            times.append(round(max(times[-1], stop - 0.15), 3))  # sem isto o texto do fim parecia sumir antes da hora
        tracks: list[dict] = []
        previous_small, previous_items, read = None, [], 0
        # Entre as amostras, 10 quadros por segundo passam só por uma comparação barata. Se a cena está parada e algo pequeno
        # muda (um aviso que pisca), aquele quadro também é lido. Em cena agitada nada muda em relação à amostragem comum.
        adaptive = stop - start <= ADAPTIVE_LIMIT_S
        extra, spare = 0, max(6, len(times) // 3)
        last_small, calm = None, 0
        wanted = iter(times)
        target = next(wanted, None)
        with heavy_slot():
            # uma decodificação só; OCR apenas quando a imagem muda
            # o ffmpeg descarta os quadros intermediários antes de escalar/copiar
            shortest = min((s["duration"] for s in scenes), default=step)
            every = 0.1 if adaptive else max(0.1, min(step, shortest / 2) * 0.95)
            for t, frame in iter_frames(p, 960, start, end, every=every):
                if target is None and not adaptive:
                    break
                due = target is not None and t + 1e-3 >= target
                if not due and not adaptive:
                    continue
                while target is not None and target <= t + 1e-3:
                    target = next(wanted, None)
                current_job.get().check()
                small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 160))
                changed = 1.0 if previous_small is None else float((cv2.absdiff(small, previous_small) > 40).mean())
                moved = 1.0 if last_small is None else float((cv2.absdiff(small, last_small) > 12).mean())
                steady, last_small = calm >= 3, small
                calm = calm + 1 if moved < 0.002 else 0
                if changed < 0.002:
                    items = previous_items
                elif not due and not (steady and changed < 0.25 and extra < spare):
                    continue
                else:
                    extra += not due
                    items = read_image(frame, fast=True)
                    read += 1
                    previous_small, previous_items = small, items
                for item in items:
                    for tr in tracks:
                        if tr["end"] >= t - step * 1.8 - 0.01 and tr["end"] < t and _same(tr, item):
                            tr["end"] = round(t, 3)
                            if item["confidence"] > tr["confidence"]:
                                tr.update(text=item["text"], confidence=item["confidence"],
                                          bbox=item["bbox"], source_frame_s=round(t, 3))
                            break
                    else:
                        tracks.append(item | {"start": round(t, 3), "end": round(t, 3),
                                              "source_frame_s": round(t, 3)})
        for tr in tracks:
            tr["tags"] = tags_for(tr["text"])
        return {"texts": tracks, "frames_read": read, "frames_sampled": len(times),
                "time_precision_s": round(step, 3),
                "extra_reads": extra,
                "note": "Início/fim têm a precisão do intervalo de amostragem; em cena parada, de 0,1 s."}

    params = {"v": 2, "i": interval, "max": max_frames, "s": start, "e": end, "latin": latin_model() is not None}
    return cached(p, "ocr", params, compute)[0]


def detect_subtitles(path: str) -> dict:
    """Legendas queimadas: textos centralizados, na metade inferior, que mudam ao longo do tempo."""
    texts = extract_text_timeline(path)["texts"]
    subs = [t for t in texts if t["bbox"][1] > 0.5 and abs(t["bbox"][0] + t["bbox"][2] / 2 - 0.5) < 0.18]
    changing = len({_norm(t["text"]) for t in subs}) >= 2
    return {"burned_in_subtitles_likely": changing, "items": subs,
            "embedded_tracks": get_metadata(path).get("subtitle_tracks", [])}
