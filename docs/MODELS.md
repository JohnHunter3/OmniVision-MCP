# Modelos

`omnivision models list | install [nomes|all|demucs]`. Downloads só acontecem por comando explícito
(exceto o OCR, baixado pelo RapidOCR na primeira inicialização). O SHA-256 é registrado no primeiro
download e conferido nos seguintes.

| modelo | uso | licença | tamanho | roda em |
|---|---|---|---|---|
| whisper ggml-small | transcrição | MIT | 488 MB | GPU via Vulkan, CPU como reserva |
| PP-OCRv5 latin mobile | OCR | Apache-2.0 | dezenas de MB | CPU |
| YOLOX-s ONNX | objetos (COCO) | Apache-2.0 | 36 MB | CPU |
| CED-tiny ONNX | sons (AudioSet) | Apache-2.0 | 28 MB | CPU |
| Silero VAD | voz | MIT | 1 MB | CPU |
| pyannote segmentation 3.0 + WeSpeaker ResNet34 | falantes | MIT / CC-BY-4.0 | 34 MB | CPU |
| htdemucs (opcional) | separação de fontes | MIT | venv 1,1 GB | CPU |

Visão e linguagem (opcional): defina `ollama_vision_model` para habilitar `describe_scene`. Não há
modelo instalado nem validado; o padrão é entregar os quadros ao modelo multimodal do cliente.

## GTX 1650

A GPU só é usada se houver VRAM livre acima de `min_free_vram_mb` (padrão 1200). Uma tarefa pesada
por vez; modelos são liberados ao fim (classificação e falantes) ou mantidos pequenos.

## Bibliotecas

| pacote | licença |
|---|---|
| mcp | MIT |
| numpy, scipy, soundfile, psutil, uvicorn, starlette | BSD |
| opencv-python-headless, rapidocr, sherpa-onnx | Apache-2.0 |
| onnxruntime, pydantic | MIT |
| librosa | ISC |
| FFmpeg (externo) | GPL/LGPL conforme a compilação |
| whisper.cpp (externo) | MIT |
