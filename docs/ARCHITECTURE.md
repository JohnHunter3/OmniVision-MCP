# Arquitetura

```
cliente MCP ──STDIO/HTTP──> server.py (11 ferramentas) ──> ops.py (registro de operações)
CLI (cli.py) ─────────────────────────────────────────────────┘
                 analyze.py: modos, linha do tempo, busca
   media.py  video.py  ocr.py  vision.py  audio.py  transcribe.py  music.py  social.py  integrations.py
                 core.py: configuração, segurança, subprocessos, cache, recursos
                 FFmpeg/FFprobe · whisper.cpp · ONNX Runtime · sherpa-onnx · librosa
```

- **Processo por cliente.** Cada cliente sobe o seu servidor STDIO; o compartilhamento é pelo disco.
  Encerrar um cliente não afeta os outros.
- **Cache por conteúdo.** `~/.cache/omnivision/content/<sha>/<operação>-<hash>.json`. A chave inclui
  SHA-256 do arquivo, parâmetros e versão do pacote. Mudou o arquivo, o modelo ou a versão: recalcula.
  Resultados parciais (com `warnings`) não são gravados como finais.
- **Sem processamento duplicado.** Trava `flock` por chave; o kernel libera se o processo morrer.
- **Fila de tarefas pesadas.** `heavy.lock` permite um modelo por vez entre todos os processos.
- **PTS reais.** Os tempos vêm do `showinfo` do FFmpeg, inclusive com FPS variável.
- **Uma decodificação** gera cortes, fades, preto, congelamento, movimento e quadros representativos.
- **Economia de contexto.** `analyze_video` devolve resumo + `analysis_id` + um mosaico; o detalhe é
  paginado. Operações avançadas ficam atrás de `list_operations`/`run_operation`.

Decisões e motivos: [../DECISIONS.md](../DECISIONS.md).
