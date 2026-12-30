# Catálogo de modelos

Fonte: `CATALOG` em `src/omnivision/models.py`. Tamanhos são aproximados, como no código.

```bash
omnivision models list                  # situação de cada modelo
omnivision models install <nome> ...    # um ou mais nomes
omnivision models install all           # todo o catálogo (sem demucs)
omnivision models install demucs        # separação de fontes, em venv própria
```

Downloads só acontecem por comando explícito. O SHA-256 é registrado no primeiro download, em
`<nome>.sha256`, e conferido nos seguintes. Checksum diferente aborta a instalação. A soma do
catálogo sem demucs é de cerca de 0,9 GB.

| nome | uso | licença | MB | origem |
|---|---|---|---|---|
| `whisper-small` | transcrição multilíngue (ggml-small, whisper.cpp) | MIT | 488 | huggingface.co, `ggerganov/whisper.cpp` |
| `yolox-s` | detecção de objetos (80 classes COCO), ONNX | Apache-2.0 | 36 | GitHub, `Megvii-BaseDetection/YOLOX` |
| `audio-tagger` | classificação de sons (AudioSet, CED-tiny) | Apache-2.0 | 28 | GitHub, releases do sherpa-onnx |
| `silero-vad` | detecção de voz | MIT | 1 | GitHub, releases do sherpa-onnx |
| `diar-segmentation` | segmentação de falantes (pyannote 3.0) | MIT | 7 | GitHub, releases do sherpa-onnx |
| `diar-embedding` | vetor de voz para agrupar falantes (WeSpeaker ResNet34) | CC-BY-4.0 | 27 | GitHub, releases do sherpa-onnx |
| `clip-vision` | busca semântica e ambientes (CLIP ViT-B/32, int8) | MIT | 89 | huggingface.co, `Xenova/clip-vit-base-patch32` |
| `clip-text` | texto da busca semântica (CLIP) | MIT | 65 | huggingface.co, `Xenova/clip-vit-base-patch32` |
| `clip-tokenizer` | vocabulário do CLIP | MIT | 2 | huggingface.co, `Xenova/clip-vit-base-patch32` |
| `face-yunet` | detecção de rostos e 5 pontos (não identifica pessoas) | MIT | 1 | huggingface.co, `opencv/face_detection_yunet` |
| `face-expression` | expressão facial aparente | Apache-2.0 | 5 | huggingface.co, `opencv/facial_expression_recognition` |
| `pose-movenet` | pose corporal (17 pontos) | Apache-2.0 | 10 | huggingface.co, `Xenova/movenet-singlepose-lightning` |
| `segment-u2netp` | recorte do assunto principal | Apache-2.0 | 5 | GitHub, `danielgatis/rembg` (release v0.0.0) |
| `tts-supertonic` | narração em 31 idiomas, 10 vozes (Supertonic 3, int8) | OpenRAIL-M | 128 | GitHub, releases do sherpa-onnx |
| `speech-denoiser` | redução de ruído de fala, 48 kHz (DPDFNet-2) | Apache-2.0 | 11 | GitHub, releases do sherpa-onnx |

"Releases do sherpa-onnx" são arquivos de `github.com/k2-fsa/sherpa-onnx/releases`.

## Licença do `tts-supertonic` (OpenRAIL-M)

A licença registrada é OpenRAIL-M. A nota em `src/omnivision/voice.py` diz que ela permite uso
comercial. Também proíbe imitar pessoas sem consentimento e publicar sem deixar claro que o
conteúdo foi gerado por máquina. Os termos completos têm restrições de uso. Leia o texto da
licença antes de usar a voz em trabalho comercial.

## OCR

`ocr-latin` (PP-OCRv5 latino, Apache-2.0, 8 MB) está no catálogo, com SHA-256 fixado. A detecção e o modelo reserva vêm no
pacote `rapidocr`. Instalações anteriores que já tinham o arquivo dentro do pacote continuam a usá-lo.

## Fora do catálogo

- **demucs (htdemucs)**: `omnivision models install demucs` cria `demucs-venv` em `data_dir`, com
  torch (CPU), torchaudio e demucs. A licença não é verificada pelo código. Tamanho não medido.
- **Whisper já instalado**: `find_whisper_model()` aceita `whisper_model` (caminho) e procura
  `ggml-small`, `ggml-medium`, `ggml-base` e `ggml-tiny` em `models_dir` e nas pastas de
  whisper.cpp conhecidas (`WHISPER_DIRS` em `models.py`).
- **Visão via Ollama**: `ollama_vision_model` aponta para um modelo do usuário. O OmniVision não
  instala nem valida nenhum modelo de visão.

## GPU

`gpu_usable()` (`core.py`) decide o uso da GPU. Só usa se houver VRAM livre acima de
`min_free_vram_mb` (padrão 1200 MB) e `use_gpu` não for `never`. No whisper, se a GPU falhar duas
vezes, a transcrição segue na CPU (`-ng`), com aviso no log.
