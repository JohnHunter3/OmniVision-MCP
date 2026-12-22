# Licenças de terceiros

Este documento lista o que o próprio código e os pacotes instalados declaram. Não é parecer
jurídico. Antes de redistribuir ou usar comercialmente, leia os textos originais.

## Dependências diretas (`pyproject.toml`)

Licença lida em `.venv/lib/python3.13/site-packages/<pacote>.dist-info/METADATA`, em 2026-12-22.
A ordem de leitura foi: campo `License-Expression`, depois `License`, depois o classificador.

| pacote | versão | licença | campo lido |
|---|---|---|---|
| mcp | 2.4.0 | MIT | License |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | License-Expression |
| scipy | 1.18.1 | BSD | classificador (o campo License traz só o texto de copyright) |
| opencv-python-headless | 5.1.0.95 | Apache-2.0 | License ("Apache 2.0") |
| onnxruntime | 1.32.0 | MIT | License |
| rapidocr | 3.10.1 | Apache-2.0 | License-Expression |
| librosa | 1.1.0 | ISC | License-Expression |
| soundfile | 0.14.0 | BSD-3-Clause | License |
| sherpa-onnx | 2.0.4 | Apache-2.0 | License ("Apache licensed, as found in the LICENSE file") |
| psutil | 7.2.2 | BSD-3-Clause | License |
| opentimelineio | 0.18.1 | Apache-2.0 | License ("Apache 2.0 License") |
| tokenizers | 0.23.3 | Apache-2.0 | classificador (sem campo License) |
| pillow | 13.0.0 | MIT-CMU | License-Expression |

Dependências de desenvolvimento (`[project.optional-dependencies] dev`). Não são distribuídas
com o programa:

| pacote | versão | licença |
|---|---|---|
| pytest | 9.2.0 | MIT |
| pytest-xdist | 3.9.0 | MIT |
| mido | 1.3.3 | MIT |
| pyflakes | 4.1.0 | MIT |

## Modelos (`src/omnivision/models.py`)

O repositório não redistribui os pesos. Eles são baixados da origem por `omnivision models install`.
A licença abaixo é a registrada no código. Detalhes de uso em `MODEL_CATALOG.md`.

| modelo | licença |
|---|---|
| whisper-small (ggml) | MIT |
| yolox-s | Apache-2.0 |
| audio-tagger (CED-tiny) | Apache-2.0 |
| silero-vad | MIT |
| diar-segmentation (pyannote 3.0) | MIT |
| diar-embedding (WeSpeaker ResNet34) | CC-BY-4.0 |
| clip-vision, clip-text, clip-tokenizer | MIT |
| face-yunet | MIT |
| face-expression | Apache-2.0 |
| pose-movenet | Apache-2.0 |
| segment-u2netp | Apache-2.0 |
| speech-denoiser (DPDFNet-2) | Apache-2.0 |
| **tts-supertonic (Supertonic 3, int8)** | **OpenRAIL-M** |

**Destaque: OpenRAIL-M (tts-supertonic).** A nota em `src/omnivision/voice.py` diz que a licença
permite uso comercial, com restrições. A restrição citada é não imitar pessoas sem consentimento
e não publicar sem deixar claro que o conteúdo é gerado por máquina. Essa nota é do código, não
do texto oficial da licença. Leia o texto da OpenRAIL-M e a página do modelo antes de uso
comercial da voz.

Demucs (htdemucs) é instalado à parte por `models install demucs`. Sua licença não está registrada
no código. Confira o pacote antes de uso.

## Programas externos (apenas citados)

O OmniVision chama estes programas. Não os distribui. A licença depende de como você os instalou.
Não há licença registrada no código para eles, salvo onde indicado.

- **FFmpeg / ffprobe**: a build instalada nesta máquina declara `--enable-gpl` e
  `--enable-version3` (`ffmpeg -version`). Builds com essas opções seguem GPLv3. Builds sem elas
  podem ser LGPL.
- **whisper.cpp (`whisper-cli`)**, Blender, REAPER, SONORA, Krita, Inkscape, Natron, Remotion,
  Node, Chromium, Kdenlive, MLT (`melt`), Ollama, DaVinci Resolve, ImageMagick, SoX, FluidSynth,
  Material Maker, Hunspell e eSpeak NG: licença não verificada no código.
  Confira a licença de cada um na instalação.

Fontes de modelos e programas são de terceiros. O uso comercial depende dos termos de cada um.
