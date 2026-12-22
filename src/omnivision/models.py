"""Catálogo de modelos locais: download explícito, checksum e localização."""

from __future__ import annotations

import hashlib
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from .core import OmniError, config, file_lock

_HF = "https://huggingface.co"
_SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download"

# nome -> (url, arquivo/pasta final, descrição, licença, MB aprox., grupo)
CATALOG: dict[str, tuple[str, str, str, str, int, str]] = {
    "yolox-s": ("https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx",
                "yolox_s.onnx", "Detecção de objetos (80 classes COCO)", "Apache-2.0", 36, "core"),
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


def install(name: str, progress=lambda msg: None) -> Path:
    if name not in CATALOG:
        raise OmniError(f"Modelo desconhecido: {name}. Opções: {', '.join(CATALOG)}")
    url, filename, *_ = CATALOG[name]
    with file_lock(config().models_dir / f"{name}.lock"):
        if existing := path_of(name):
            return existing
        progress(f"Baixando {name}...")
        with tempfile.TemporaryDirectory(dir=config().models_dir) as tmp:
            part = Path(tmp) / "download"
            sha = hashlib.sha256()
            with urllib.request.urlopen(url, timeout=60) as resp, part.open("wb") as out:
                expected = int(resp.headers.get("Content-Length") or 0)
                while chunk := resp.read(1 << 20):
                    out.write(chunk)
                    sha.update(chunk)
            if expected and part.stat().st_size != expected:
                raise OmniError(f"Download incompleto de {name}.")
            pin = config().models_dir / f"{name}.sha256"
            if pin.is_file() and pin.read_text().split()[0] != sha.hexdigest():
                raise OmniError(f"Checksum de {name} difere do registrado; abortado.")
            target = config().models_dir / filename
            if url.endswith(".tar.bz2"):
                with tarfile.open(part) as tar:
                    tar.extractall(Path(tmp) / "x", filter="data")
                (Path(tmp) / "x" / filename).rename(target)
            else:
                part.rename(target)
            pin.write_text(sha.hexdigest() + f"  {filename}\n")
        return target
