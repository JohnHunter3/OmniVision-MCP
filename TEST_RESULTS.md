# Testes

`.venv/bin/python -m pytest -q` → **39 passed** (2026-12-22), cerca de 2–4 min.

Cobre: metadados (vertical, rotação, VFR, sem áudio, só áudio, imagem, legenda), arquivos corrompidos,
segurança de caminhos e playlist maliciosa, PTS dos quadros, cortes, preto e fades, OCR em português,
loudness, silêncio, clipping, VAD, transcrição, BPM/tom/acordes, linha do tempo, busca, cache,
concorrência, cancelamento, interrupção, timeout, limite de memória, queda de GPU para CPU
(whisper-cli simulado que falha com GPU), LRU, exportações, protocolo MCP via STDIO e HTTP, dois
clientes em paralelo.

Manual: Demucs 4 stems (16 s de áudio em 35 s, CPU); script do Blender headless; script FFmpeg;
NVENC/NVDEC.

Mídia: toda sintética (`tests/synth.py`). Nenhum arquivo pessoal foi lido.
