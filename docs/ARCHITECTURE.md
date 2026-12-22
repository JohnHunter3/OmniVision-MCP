# Arquitetura

```
cliente MCP ─ STDIO/HTTP ─> server.py (15 ferramentas) ─┐
terminal ─────────────────> cli.py ─────────────────────┼─> ops.py (registro de operações)
navegador ─ 127.0.0.1 ────> dashboard.py ───────────────┘            │
                                                                    v
 entender                criar e editar                conferir            sustentar
 analyze, media, video   director, timeline, editing   quality             memory, store, projects
 ocr, vision, semantics  render, captions, color       (render → mede →    jobs, perf, capabilities
 audio, music, sound     typography, design, voice      corrige → render)  assets, adaptive, models
 transcribe, social      music_studio, blender_scene
 styles                  external, davinci, workflow
                                                                    │
                    core.py: configuração, caminhos permitidos, subprocessos, cache, trava de recursos
                                                                    │
   FFmpeg · whisper.cpp · ONNX Runtime · sherpa-onnx · librosa · Blender · REAPER/SONORA · Remotion · Natron
```

## Ideias centrais

- **Um módulo por domínio, sem camadas extras.** Uma operação é uma função com documentação. `ops.py` a registra e as
  ferramentas MCP, o terminal e o painel passam a enxergá-la.
- **Timeline universal.** A edição é um JSON (`timeline.py`) com vídeo, sobreposições, áudio, legendas, títulos, cor e marcadores.
  O render, a revisão e as exportações leem esse mesmo arquivo. Campo desconhecido é recusado.
- **Edição não destrutiva.** As mídias são citadas por caminho e hash. Cada mudança grava uma versão nova da timeline.
- **Render em segmentos.** Cada clipe vira um trecho em cache. Mudar um clipe refaz só aquele trecho, e uma queda no meio é
  retomada com os trechos prontos.
- **Processo por cliente.** Cada cliente sobe o próprio servidor STDIO. O compartilhamento é pelo disco, e encerrar um não
  afeta os outros.
- **Uma tarefa pesada por vez.** `heavy.lock` vale entre todos os processos. O kernel libera a trava se o processo morrer.
- **Fila em SQLite.** `jobs.py` guarda tarefas e fluxos com dependências. Uma tarefa cujo processo sumiu volta para a fila.
- **Cache por conteúdo.** A chave usa o hash do arquivo, os parâmetros e a impressão digital do código. Resultado parcial não
  é gravado como final.
- **Memória separada do cache.** `studio.db` guarda preferências, estilos, acervo e tarefas. Limpar o cache não a apaga.
- **Pouco contexto.** As respostas são resumos com limite de tamanho. O detalhe sai por página ou campo.

## Extensão

1. Escreva a função no módulo do domínio, com parâmetros tipados e documentação.
2. Registre em `REGISTRY` (`ops.py`). Se depender de um programa, acrescente a área em `capabilities.py` com um teste real.
3. Rode `scripts/gen_tools_doc.py` e adicione um teste em `tests/`.

Decisões e motivos: [../DECISIONS.md](../DECISIONS.md). Fluxos: [WORKFLOWS.md](WORKFLOWS.md).
