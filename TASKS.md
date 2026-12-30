# Tarefas

## Fila

- [ ] **PORT-MUSIC-01** (alta, **aberta**) — OmniVision Unified.
  Validado: instalação única, atualização com dados preservados, diagnóstico por operação, gêneros e MIDI sem SONORA.
  Falta: produção de estúdio sem componentes privados; prova em um segundo computador; CI remota da linha Unified.
  Especificação: registro interno. Relatórios: PORT-MUSIC-01, QA-01.
- [ ] **DIST-01** — direitos de distribuição de SONORA e Production: sem licença nem fonte pública. Seguem como integração externa.
  Inclui o caminho fixo `~/Music/Production` dentro do SONORA.
- [x] **DL-01** — download de modelo retoma de onde parou (testado com servidor local; não testado contra os servidores reais).
- [ ] Ouvir o MIDI gerado sem SONORA e dizer se serve.

Dependem de você:
- [ ] Reiniciar o Claude Desktop e o Codex e pedir uma análise em cada um.
- [ ] Abrir uma entrega `davinci` no Resolve: Workspace > Console > Py3, colar a linha indicada.
- [ ] Abrir um `.kdenlive` exportado no Kdenlive.
- [ ] Ouvir uma música gerada e dizer o que achou.

Desenvolvimento:
- [ ] Medir a transcrição com voz humana autorizada.
- [ ] Medir dissoluções, movimento de câmera e rastreamento com vídeo real.
- [ ] Ver o [ROADMAP](ROADMAP.md).

## 1.1.0

- [x] Annotations, security fixes, packaging, CI files, documentation, demos, benchmarks ([docs/RELEASE_1.1.0.md](docs/RELEASE_1.1.0.md))
- [x] Push, pull request and first CI run ([PR #1](https://github.com/JohnHunter3/OmniVision-MCP/pull/1))
- [ ] Merge (needs authorization)
- [ ] PyPI and MCP Registry (needs authorization)
