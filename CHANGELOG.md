# Changelog

## Não lançado (dev/1.0)

A 0.1.0 analisava. Esta versão também cria, edita, revisa e lembra.

### Novo
- **Produção completa:** `produce_video` vai do pedido ao vídeo final, com revisão e projeto editável.
- **Edição não destrutiva:** timeline universal, versões, prévias, render em trechos e retomada depois de queda.
- **Estilo:** extração da técnica de uma referência e aplicação em outra mídia; estilos salvos e combinados.
- **Análise:** edição, cor, tipografia, efeitos sonoros, conteúdo por texto livre, rostos, pose e enquadramento.
- **Memória criativa:** preferências por projeto, domínio ou gerais, com origem, confiança e histórico.
- **Direção:** briefing, roteiro, storyboard, pré-produção, variações, reenquadramento e cortes curtos de vídeo longo.
- **Criação:** peças gráficas em SVG, motion graphics e cenas no Blender, música no REAPER pelo SONORA, narração e limpeza de voz.
- **Controle de qualidade:** mede a entrega, separa defeito técnico de escolha artística e corrige em ciclos limitados.
- **Programas:** Remotion, Natron, Krita, Inkscape, OTIO, Kdenlive/MLT, EDL, `.blend` e entrega para o DaVinci Resolve.
- **Operação:** fila persistente, cinco modos de desempenho, painel local, acervo, backup, atualização com reversão e desinstalação.
- Quatro ferramentas MCP (`produce_video`, `creative_memory`, `jobs`, `get_capabilities`) e a skill `omnivision-studio`.

### Mudou
- Análise `standard` de um Reel de 20 s caiu de 33 s para 21 s, com menos CPU e memória.
- O cache considera o código: mudar um algoritmo invalida só o resultado antigo.
- `docs/TOOLS.md` virou `docs/MCP_TOOLS.md`, e `docs/MODELS.md` virou `docs/MODEL_CATALOG.md`.

### Corrigido
- Queda do Python (código 139) quando dois processos usavam o librosa pela primeira vez ao mesmo tempo.
- Falha passageira do Whisper na GPU agora é repetida antes de usar a CPU.
- Testes que dependem de modelos são pulados quando os modelos não estão instalados.

### Compatibilidade
- As 11 ferramentas e as operações da 0.1.0 continuam com os mesmos nomes.

## 0.1.0 — 2026-12-22
- Primeira versão: servidor MCP (STDIO/HTTP), CLI, análise audiovisual, cache compartilhado,
  integração com Claude Code, Claude Desktop e Codex, skill `omnivision-analysis`, scripts, testes e
  benchmark.
