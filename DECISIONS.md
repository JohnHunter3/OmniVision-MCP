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

## 1.0

- As 11 ferramentas da 0.1.0 permanecem; funções novas passam por `run_operation` para não gastar contexto.
- Direção, revisão e memória são regras determinísticas: não gastam tokens e podem ser testadas.
- Música usa o SONORA já instalado, sem duplicar catálogo nem motor do REAPER.
- Render próprio em segmentos com FFmpeg, em vez de depender de um editor aberto.
- Librosa roda sob a trava global e com cache próprio do numba: a compilação simultânea corrompia o cache.
- `tokenizers` fica abaixo de 1.0 (a 1.0.0 não tem `encode`).
- DaVinci Resolve recebe mídia em DNxHR/PCM e um script para o Console: o controle externo só é configurável na edição Studio.
