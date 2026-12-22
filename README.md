# OmniVision MCP

Servidor MCP local que dá a qualquer IA compatível a capacidade de analisar vídeos, áudios,
músicas e imagens: metadados, quadros reais, cenas e transições, OCR, transcrição, medições de
áudio, classificação de sons, objetos, análise musical e uma linha do tempo sincronizada.

Tudo roda no computador. Nenhum arquivo é enviado para a nuvem e nenhuma chave de API é necessária.

## Uso

Na IA (Claude Code, Claude Desktop ou Codex), basta:

> Analise esse vídeo: ~/Videos/reel.mp4

No terminal:

```bash
omnivision analyze video.mp4                 # resumo (modo auto)
omnivision analyze video.mp4 --mode deep
omnivision inspect video.mp4 --time 00:00:15
omnivision search video.mp4 "parcela"
omnivision transcribe video.mp4 --export srt
omnivision music beat.wav --reaper
omnivision compare a.mp4 b.mp4
omnivision ops                               # todas as operações
omnivision doctor
```

## Instalação

```bash
git clone https://github.com/JohnHunter3/OmniVision-MCP ~/Projects/OmniVision-MCP
~/Projects/OmniVision-MCP/scripts/install.sh
```

## Desempenho medido

i5-10300H, GTX 1650, vídeo sintético de 60 s em 1080x1920. Detalhes em [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

| modo | 1ª vez | repetição (cache) | pico de RAM |
|---|---|---|---|
| quick | 9,8 s | 0,36 s | 216 MB |
| standard | 55,8 s | 0,36 s | 850 MB |
| deep | 116 s | 0,36 s | 1,2 GB |

## Documentação

[Arquitetura](docs/ARCHITECTURE.md) · [Instalação](docs/INSTALLATION.md) · [Clientes MCP](docs/MCP_CLIENTS.md) ·
[Ferramentas](docs/TOOLS.md) · [Modelos](docs/MODELS.md) · [Benchmarks](docs/BENCHMARKS.md) ·
[Problemas](docs/TROUBLESHOOTING.md) · [Privacidade](docs/PRIVACY.md) · [Limitações](docs/LIMITATIONS.md)

## Roadmap

- Cliente para provedor multimodal externo (opt-in, desligado por padrão).
- Modelo local de visão e linguagem validado neste hardware.
- ONNX Runtime com CUDA para detecção de objetos.
- Validação das exportações dentro do REAPER, Kdenlive (interface) e DaVinci Resolve.

Licença MIT.
