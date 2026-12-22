# Benchmarks

Reproduzir: `scripts/benchmark.sh` (gera `benchmarks/results.json`; cache isolado).

Ambiente: CachyOS, i5-10300H, GTX 1650 4 GB, 16 GB RAM, com outros programas abertos (inclusive
Blender). Mídia: 60 s, 1080x1920, 12 cenas, texto na tela e voz sintética.

| modo | 1ª vez | CPU (s) | pico RAM | VRAM extra | com cache | cache em disco | resumo |
|---|---|---|---|---|---|---|---|
| quick | 9.81 s | 22.4 | 216 MB | 2 MB | 0.36 s | 0.16 MB | 969 caracteres |
| standard | 55.78 s | 127.7 | 850 MB | 828 MB | 0.36 s | 4.51 MB | 2500 caracteres |
| deep | 116.22 s | 323.6 | 1225 MB | 840 MB | 0.36 s | 4.68 MB | 2585 caracteres |

Contexto (estimativa, modo standard): resumo ≈ 625 tokens; JSON completo ≈ 46 mil; enviar um quadro
por segundo ≈ 84 mil. O mosaico anexado custa alguns milhares de tokens à parte.
O esquema das 11 ferramentas tem cerca de 5 mil caracteres.

Otimização medida: OCR do modo standard caiu de 36,7 s para 10,7 s descartando quadros no próprio
FFmpeg. A transcrição (~26 s para 60 s de áudio) é hoje a etapa mais lenta.

GPU: CUDA, NVENC e NVDEC funcionam no FFmpeg; o whisper.cpp do sistema usa Vulkan. CPU por operação
e uso percentual da GPU não foram medidos, só tempo de CPU e variação de VRAM.
