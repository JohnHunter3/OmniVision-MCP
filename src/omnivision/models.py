"""Catálogo de modelos locais: download explícito, checksum e localização."""

from __future__ import annotations

import hashlib
import http.client
import json
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from . import host
from .core import OmniError, config, file_lock

_HF = "https://huggingface.co"
_SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download"

# nome -> (url, arquivo/pasta final, descrição, licença, MB aprox., grupo)
CATALOG: dict[str, tuple[str, str, str, str, int, str]] = {
    "yolox-s": ("https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx",
                "yolox_s.onnx", "Detecção de objetos (80 classes COCO)", "Apache-2.0", 36, "core"),
    "ocr-latin": ("https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/latin_PP-OCRv5_rec_mobile.onnx",
                  "latin_PP-OCRv5_rec_mobile.onnx", "Leitura de texto em alfabeto latino (PP-OCRv5)", "Apache-2.0", 8, "core"),
    "silero-vad": (f"{_SHERPA}/asr-models/silero_vad.onnx", "silero_vad.onnx",
                   "Detecção de voz", "MIT", 1, "core"),
    "audio-tagger": (f"{_SHERPA}/audio-tagging-models/sherpa-onnx-ced-tiny-audio-tagging-2024-04-19.tar.bz2",
                     "sherpa-onnx-ced-tiny-audio-tagging-2024-04-19",
                     "Classificação de sons (AudioSet, CED-tiny)", "Apache-2.0", 28, "core"),
    "whisper-small": ("https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin",
                      "ggml-small.bin", "Transcrição multilíngue", "MIT", 488, "asr"),
    "diar-segmentation": (
        f"{_SHERPA}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
        "sherpa-onnx-pyannote-segmentation-3-0", "Segmentação de falantes", "MIT", 7, "speakers"),
    "diar-embedding": (f"{_SHERPA}/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx",
                       "wespeaker_resnet34.onnx", "Vetor de voz (agrupar falantes)", "CC-BY-4.0", 27,
                       "speakers"),
    "clip-vision": (f"{_HF}/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model_quantized.onnx",
                    "clip_vision.onnx", "Busca semântica e ambientes (CLIP ViT-B/32, int8)", "MIT", 89, "semantic"),
    "clip-text": (f"{_HF}/Xenova/clip-vit-base-patch32/resolve/main/onnx/text_model_quantized.onnx",
                  "clip_text.onnx", "Texto da busca semântica (CLIP)", "MIT", 65, "semantic"),
    "clip-tokenizer": (f"{_HF}/Xenova/clip-vit-base-patch32/resolve/main/tokenizer.json",
                       "clip_tokenizer.json", "Vocabulário do CLIP", "MIT", 2, "semantic"),
    "face-yunet": (f"{_HF}/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
                   "face_yunet.onnx", "Detecção de rostos e 5 pontos (não identifica pessoas)", "MIT", 1, "people"),
    "face-expression": (
        f"{_HF}/opencv/facial_expression_recognition/resolve/main/"
        "facial_expression_recognition_mobilefacenet_2022july.onnx",
        "face_expression.onnx", "Expressão facial aparente", "Apache-2.0", 5, "people"),
    "pose-movenet": (f"{_HF}/Xenova/movenet-singlepose-lightning/resolve/main/onnx/model.onnx",
                     "movenet.onnx", "Pose corporal (17 pontos)", "Apache-2.0", 10, "people"),
    "segment-u2netp": ("https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx",
                       "u2netp.onnx", "Recorte do assunto principal", "Apache-2.0", 5, "people"),
    "tts-supertonic": (f"{_SHERPA}/tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2",
                       "sherpa-onnx-supertonic-3-tts-int8-2026-05-11",
                       "Narração em 31 idiomas, 10 vozes (Supertonic 3, int8)", "OpenRAIL-M", 128, "voice"),
    "speech-denoiser": (f"{_SHERPA}/speech-enhancement-models/dpdfnet2_48khz_hr.onnx", "dpdfnet2_48khz_hr.onnx",
                        "Redução de ruído em fala, 48 kHz (DPDFNet-2)", "Apache-2.0", 11, "voice"),
}
# SHA-256 do arquivo baixado. Um download diferente é recusado; modelo sem linha aqui é fixado no primeiro uso.
SHA256 = {
    "whisper-small": "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b",
    "ocr-latin": "b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a",
    "yolox-s": "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
    "silero-vad": "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
    "audio-tagger": "84baf315b57d61aa69480c4fee878dab54cbc7be3e877db334e65d8b087e23c3",
    "diar-segmentation": "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
    "diar-embedding": "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b",
    "clip-vision": "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299",
    "clip-text": "73baab855d406190da9faa498cfedf65f15cf309f4cc7385b7b032e6d08e5c3a",
    "clip-tokenizer": "f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd",
    "face-yunet": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    "face-expression": "4f61307602fc089ce20488a31d4e4614e3c9753a7d6c41578c854858b183e1a9",
    "pose-movenet": "1ad4f8d6c2f776a9967db3993c9ca740bc350104f9d37c151dc183fc29a464ad",
    "segment-u2netp": "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8",
    "tts-supertonic": "82fa96f91c4ef8abaae3a14a3f4153facf88bed821d1f7331cec2700f432c427",
    "speech-denoiser": "0b399f8a58dc4d70d8cd97541f5c39869406145193b957d00a03b66070944928",
}
# Modelos Whisper já presentes no sistema são reaproveitados.
WHISPER_DIRS = [Path.home() / ".local/share/joao-media/models",
                Path.home() / ".local/share/whisper.cpp", Path("/usr/share/whisper.cpp/models")]


def find_whisper_model() -> Path | None:
    if config().whisper_model:
        p = Path(config().whisper_model).expanduser()
        return p if p.is_file() else None
    for d in [config().models_dir, *WHISPER_DIRS]:
        for name in ("ggml-small.bin", "ggml-medium.bin", "ggml-base.bin", "ggml-tiny.bin"):
            if (d / name).is_file():
                return d / name
    return None


def path_of(name: str) -> Path | None:
    if name == "whisper-small" and (w := find_whisper_model()):
        return w
    target = config().models_dir / CATALOG[name][1]
    return target if target.exists() else None


def require(name: str) -> Path:
    found = path_of(name)
    if not found:
        raise OmniError(f"Modelo '{name}' não instalado. Rode: omnivision models install {name}")
    return found


def status() -> list[dict]:
    return [{"name": n, "installed": path_of(n) is not None, "group": g, "size_mb": mb,
             "license": lic, "use": desc, "path": str(path_of(n) or "")}
            for n, (_u, _f, desc, lic, mb, g) in CATALOG.items()]


# whisper-cli para Windows: não há pacote no winget. No Linux e no macOS vem do gerenciador de pacotes.
WHISPER_ZIP = ("https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-bin-x64.zip",
               "ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b", 8)


def whisper_package() -> bool:
    return host.WINDOWS


def install_whisper(progress=lambda msg: None) -> Path:
    """Baixa o whisper.cpp oficial, confere o hash e extrai em data_dir/bin/whisper."""
    import zipfile
    url, expected, size = WHISPER_ZIP
    target = host.app_dir("data") / "bin/whisper"
    with file_lock(config().models_dir / "whisper-cli.lock"):
        if not (target / "whisper-cli.exe").is_file():
            progress("Baixando whisper-cli...")
            part = _download("whisper-cli", url, size, progress)
            if hashlib.sha256(part.read_bytes()).hexdigest() != expected:
                part.unlink()
                raise OmniError("Checksum do whisper-cli difere do registrado; abortado.")
            with tempfile.TemporaryDirectory(dir=config().data_dir) as tmp, zipfile.ZipFile(part) as z:
                for item in z.infolist():  # só os arquivos da pasta Release, sem subpastas nem caminhos absolutos
                    name = Path(item.filename).name
                    if not item.is_dir() and Path(item.filename).parent.name == "Release" and name:
                        (Path(tmp) / name).write_bytes(z.read(item))
                shutil.copytree(tmp, target, dirs_exist_ok=True)
            part.unlink()
    return target / "whisper-cli.exe"


def _download(name: str, url: str, size_mb: int, progress) -> Path:
    """Baixa para `.partial/<nome>.part` e continua de onde parou quando o servidor confirma que o arquivo é o mesmo."""
    free = shutil.disk_usage(config().models_dir).free / 1024**3
    if free - size_mb / 1024 < config().min_free_disk_gb:
        raise OmniError(f"Espaço em disco insuficiente para {name}: {free:.1f} GB livres, {size_mb} MB a baixar, mínimo "
                        f"a manter {config().min_free_disk_gb} GB. Nada foi baixado.")
    folder = config().models_dir / ".partial"
    folder.mkdir(exist_ok=True)
    part, meta = folder / f"{name}.part", folder / f"{name}.json"
    headers, have = {}, part.stat().st_size if part.is_file() else 0
    if have:
        try:
            saved = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        if saved.get("url") == url and saved.get("validator"):
            headers = {"Range": f"bytes={have}-", "If-Range": saved["validator"]}
    try:
        try:
            resp = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)
        except urllib.error.HTTPError as exc:
            if exc.code != 416:  # o parcial não cabe mais no arquivo do servidor
                raise
            headers, resp = {}, urllib.request.urlopen(url, timeout=60)
        with resp:
            resumed = bool(headers) and resp.status == 206 and resp.headers.get("Content-Range", "").startswith(f"bytes {have}-")
            if resp.status == 206 and not resumed:
                raise OmniError(f"O servidor devolveu um trecho inesperado de {name}; rode de novo.")
            length = int(resp.headers.get("Content-Length") or 0)
            total = length + (have if resumed else 0)
            if resumed:
                progress(f"Retomando {name} a partir de {have / 1e6:.1f} MB...")
            else:
                if have:
                    progress(f"Não é possível retomar {name} (o servidor não continua ou o arquivo mudou): baixando do início.")
                meta.write_text(json.dumps({"url": url, "validator": resp.headers.get("ETag") or resp.headers.get("Last-Modified")}), encoding="utf-8")
            with part.open("ab" if resumed else "wb") as out:
                while chunk := resp.read(1 << 20):
                    out.write(chunk)
    except (OSError, http.client.HTTPException) as exc:
        raise OmniError(f"Download incompleto de {name} ({type(exc).__name__}). Rode de novo para continuar.") from exc
    if length and part.stat().st_size != total:
        raise OmniError(f"Download incompleto de {name}. Rode de novo para continuar.")
    return part


def install(name: str, progress=lambda msg: None) -> Path:
    if name not in CATALOG:
        raise OmniError(f"Modelo desconhecido: {name}. Opções: {', '.join(CATALOG)}")
    url, filename, *_ = CATALOG[name]
    with file_lock(config().models_dir / f"{name}.lock"):
        if existing := path_of(name):
            return existing
        progress(f"Baixando {name}...")
        part = _download(name, url, CATALOG[name][4], progress)
        with tempfile.TemporaryDirectory(dir=config().models_dir) as tmp:
            sha = hashlib.sha256()
            with part.open("rb") as fh:
                while chunk := fh.read(1 << 20):
                    sha.update(chunk)
            pin = config().models_dir / f"{name}.sha256"
            expected_sha = SHA256.get(name) or (pin.read_text(encoding="utf-8").split()[0] if pin.is_file() else None)
            if expected_sha and expected_sha != sha.hexdigest():
                part.unlink()  # corrompido: a próxima tentativa começa limpa
                raise OmniError(f"Checksum de {name} difere do registrado; abortado.")
            target = config().models_dir / filename
            if url.endswith(".tar.bz2"):
                with tarfile.open(part) as tar:
                    tar.extractall(Path(tmp) / "x", filter="data")
                (Path(tmp) / "x" / filename).rename(target)
            else:
                part.rename(target)
            pin.write_text(sha.hexdigest() + f"  {filename}\n", encoding="utf-8")
            part.unlink(missing_ok=True)
            (part.parent / f"{name}.json").unlink(missing_ok=True)
            if not any(part.parent.iterdir()):
                part.parent.rmdir()
        return target
