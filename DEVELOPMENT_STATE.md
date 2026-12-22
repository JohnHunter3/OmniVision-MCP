# Estado do desenvolvimento

Arquivo de retomada: leia antes de continuar.

- **Objetivo:** OmniVision MCP 1.0.0 (estúdio criativo local). Só sobe para 1.0.0 quando os critérios essenciais funcionarem de ponta a ponta.
- **Versão do pacote:** 0.1.0 (branch `dev/1.0`)
- **Marco atual:** estúdio integrado (música, Blender, design, voz)

## Pronto e testado
- Memória, projetos versionados, fila com retomada após queda, timeline universal, render em segmentos.
- Exportação OTIO, EDL, MLT/Kdenlive e `.blend`, com duração conferida nos próprios programas.
- Análise de edição, cor, tipografia, efeitos sonoros e conteúdo (CLIP).
- Estilos, direção (roteiro, storyboard, reenquadramento, variações, cortes curtos), revisão e correção automática.

## A fazer
1. Ponte com SONORA/REAPER, Blender, peças gráficas, narração.
2. Ferramentas novas no `server.py`, painel local, scripts de instalação.
3. Os 12 cenários de validação, benchmarks, documentação, instruções dos clientes.

## Decisões
- As 11 ferramentas MCP da 0.1.0 permanecem; o resto passa por `run_operation`, para não gastar contexto.
- Música usa o SONORA já instalado (`~/Music/SONORA`), sem duplicar catálogo nem motor do REAPER.
- O cache inclui a impressão digital do código: mudar o algoritmo invalida o resultado antigo.
- `tokenizers` fica abaixo de 1.0 (a 1.0.0 não tem `encode`).

## Como testar
`.venv/bin/python -m pytest -q -n 4 --dist worksteal` (cerca de 2,5 min).
