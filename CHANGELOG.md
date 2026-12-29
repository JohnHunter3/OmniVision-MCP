# Changelog

## 1.1.0 — unreleased

Security, installation and quality. No tool or operation was removed or renamed.

### Added
- The four MCP annotations on all 15 tools ([docs/MCP_ANNOTATIONS.md](docs/MCP_ANNOTATIONS.md)) and typed choices for mode-like arguments.
- `omnivision demo`; `doctor` reports versions, NVENC, free disk and how to fix what is missing.
- Catalogued `ocr-latin` model with a pinned checksum.
- CI, CodeQL, dependency audit, Dependabot, ruff and gradual mypy.

### Fixed
- OCR no longer downloads a model the first time a tool runs.
- A non-local `ollama_url` such as `http://127.0.0.1.example.com` is now refused.
- The cache limit is applied automatically; `worker.log` is rotated; atomic writes leave no temporary file behind.
- Exporting subtitles again no longer overwrites a file that was edited; an identical export writes nothing (JSON created a new file on every repeat); two simultaneous exports never truncate each other.
- Every tool error reached the MCP client as `Error executing tool <name>`, without the reason (since 1.0.0).
- Release-hosted models are checked against SHA-256 values in the code, not only against the first download.
- A test that depended on execution order.

### Changed behaviour
- `page_size` in `get_timeline` is capped at 500 and `extract_frames` accepts at most 48 timestamps.
- `~/.kube`, `~/.docker` and `~/.config/gcloud` are blocked by default.
- Invalid values for `mode`, `aspect`, `action`, `area`, `export` and `image` are rejected by the tool schema.

## 1.0.0 — 2026-12-22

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
