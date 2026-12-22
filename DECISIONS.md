# Decisões

- Python 3.13 (uv): wheels disponíveis; o 3.14 do sistema não foi usado.
- MCP SDK 2.4 (`MCPServer`).
- RapidOCR PP-OCRv5 latino: reconheceu acentos corretamente; o modelo padrão e o v4 erravam.
- YOLOX (Apache-2.0) em vez de Ultralytics (AGPL).
- sherpa-onnx para sons, VAD e falantes: sem PyTorch no ambiente principal.
- Demucs em venv separado para não inflar o principal.
- whisper.cpp do sistema (Vulkan) reaproveitado.
- Detecção de cenas própria em NumPy/OpenCV sobre um pipe do FFmpeg: uma passada, PTS reais, sem
  PySceneDetect.
- 11 ferramentas + registro de operações para poupar contexto.
- Sem daemon: STDIO por cliente e cache em disco.
