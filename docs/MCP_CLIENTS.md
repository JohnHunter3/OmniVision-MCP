# Clientes MCP

`scripts/setup_clients.sh` faz backup em `~/.local/share/omnivision/backups/` e registra o servidor
`omnivision`, preservando os demais.

| Cliente | Onde | Registro manual |
|---|---|---|
| Claude Code | `~/.claude.json` (escopo usuário) | `claude mcp add --scope user omnivision -- ~/.local/bin/omnivision serve` |
| Claude Desktop | `~/.config/Claude/claude_desktop_config.json` | `{"mcpServers":{"omnivision":{"command":"/home/USUARIO/.local/bin/omnivision","args":["serve"]}}}` |
| Codex | `~/.codex/config.toml` | `codex mcp add omnivision -- ~/.local/bin/omnivision serve`, com `tool_timeout_sec = 900` |

A skill `omnivision-analysis` é ligada em `~/.claude/skills` e `~/.agents/skills`; um ponteiro curto é
adicionado a `~/.claude/CLAUDE.md` e `~/.codex/AGENTS.md`.

## HTTP local (opcional)

```bash
omnivision serve --http --port 8765
```

Escuta só em 127.0.0.1 e exige `Authorization: Bearer <token>` (arquivo
`~/.local/share/omnivision/http_token`, permissão 600). STDIO é o padrão e não precisa de serviço
em segundo plano.

## Estado da validação

- Claude Code: `claude mcp get omnivision` mostra *Connected*.
- Codex: registro lido por `codex mcp get`; protocolo validado com cliente MCP de teste usando o
  mesmo comando. **Nenhuma inferência foi feita no Codex**; falta o teste dentro do aplicativo.
- Claude Desktop: configuração gravada; falta reiniciar o aplicativo e conferir.
