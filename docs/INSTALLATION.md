# Instalação

## Requisitos

- Linux. O script de instalação sugere pacotes do Arch e do CachyOS.
- Python 3.13 (`requires-python` em `pyproject.toml`). O `install.sh` cria o `.venv` com `uv`.
- Obrigatórios: `ffmpeg`, `ffprobe` e `uv`. Sem eles, o `install.sh` para.
- `whisper-cli` (whisper.cpp): sem ele, a transcrição fica indisponível. O `install.sh` só avisa.
- `espeak-ng`: usado pelos testes.
- Opcionais, detectados na execução: `nvidia-smi` (GPU NVIDIA), `blender`, `reaper`, `krita`,
  `inkscape`, `melt`, `node` (Remotion), `flatpak` com Natron e `ollama`.
  Veja o estado de cada um em `omnivision plugins` e `omnivision capabilities`.

| | Mínimo | Recomendado |
|---|---|---|
| Memória | 8 GB, sem tarefas em paralelo | 16 GB |
| Disco livre | 3 GB para processar, mais 1 GB de modelos | 20 GB |
| Vídeo | não precisa de GPU | NVIDIA com 4 GB (transcrição e NVENC) |

O mínimo é estimativa pelo consumo medido (pico de 1,4 GB nos benchmarks). Só o computador de 16 GB com GTX 1650 foi testado.

## Instalar

```bash
scripts/install.sh                 # instalação completa
scripts/install.sh --no-clients    # não altera a configuração dos clientes
scripts/install.sh --no-models     # não baixa modelos
```

Outra opção faz o script sair com erro. Passos, na ordem:

1. Confere `ffmpeg`, `ffprobe` e `uv`.
2. Cria `.venv` com Python 3.13, se não existir.
3. Instala `requirements.lock`, se existir, e o pacote em modo editável com as dependências `dev`.
4. Cria `~/.local/bin/omnivision`, link para `.venv/bin/omnivision`.
5. Baixa os modelos do catálogo (`scripts/download_models.sh`). Sem `demucs`, o catálogo soma cerca de 0,9 GB.
6. Registra o OmniVision nos clientes (`scripts/setup_clients.py`).
7. Roda `omnivision doctor`.

O link do passo 4 aponta para o `.venv` do repositório. Mover ou apagar a pasta quebra a instalação.

Opcional: `omnivision models install demucs` cria uma venv em `~/.local/share/omnivision/demucs-venv`,
com torch (CPU), torchaudio e demucs, para separação de fontes.

### Clientes

`scripts/setup_clients.py` registra o servidor:

- Claude Code, com `claude mcp add --scope user`.
- Claude Desktop, em `claude_desktop_config.json`.
- Codex, com `codex mcp add`. Também grava `tool_timeout_sec = 900` no bloco do OmniVision.

Instala as skills `omnivision-analysis` e `omnivision-studio` como links em `~/.claude/skills` e
`~/.agents/skills`. Adiciona um bloco de ponteiro em `~/.claude/CLAUDE.md` e `~/.codex/AGENTS.md`.
Só altera o que encontra instalado. Antes de qualquer mudança, copia os arquivos para
`~/.local/share/omnivision/backups/<data>/`.

## Atualizar

```bash
scripts/update.sh          # pergunta antes de aplicar
scripts/update.sh --yes    # aplica sem perguntar (também: omnivision update --yes)
```

1. Recusa se houver alterações locais no git.
2. Busca o remoto e mostra os commits novos. Sem `--yes`, pede confirmação.
3. Faz backup com `omnivision backup`: `studio.db` e `config.toml`.
4. Avança com `git merge --ff-only` e reinstala as dependências.
5. Roda testes rápidos: `tests/test_core.py` e `tests/test_mcp.py`, com 4 processos.
6. Roda `omnivision doctor`.

Se algum passo falhar, o script volta o código para o commit anterior (`git reset --hard`) e
reinstala as dependências. A reversão não toca no banco. Para voltar o banco, use
`omnivision restore <nome>`.

## Remover

```bash
scripts/uninstall.sh                 # remove integrações e o executável
scripts/uninstall.sh --no-clients    # não altera a configuração dos clientes
scripts/uninstall.sh --purge         # também apaga cache, modelos e exportações
scripts/uninstall.sh --purge --yes   # igual, sem perguntar
```

- Sem `--purge`: remove as integrações nos clientes e o link `~/.local/bin/omnivision`.
  Antes, copia os arquivos de configuração dos clientes para `backups/`.
- Com `--purge`: faz backup antes. Se o backup falhar, nada é apagado. Depois apaga
  `~/.cache/omnivision` e a pasta de dados, exceto `backups/` e `studio.db*`. Isso inclui modelos,
  exportações, `demucs-venv`, log, diagnóstico e token do modo HTTP. Pergunta antes, a menos que
  use `--yes`.
- Sempre fica: o repositório, a pasta do estúdio com os projetos (`~/OmniVision-Studio`),
  `studio.db` (memória, estilos, índice do acervo) e `backups/`.

## Comandos da CLI

`omnivision <comando>`. A maioria imprime JSON.

| comando | uso |
|---|---|
| `doctor` | dependências, modelos, GPU e integrações. Sai com 1 se falta algo obrigatório |
| `status` | versão, cache, GPU, RAM livre e modelos instalados |
| `analyze ARQUIVO` | análise completa. Opções: `--mode auto/quick/standard/deep/forensic`, `--start`, `--end`, `--full` |
| `metadata`, `frames`, `transcribe`, `audio`, `music`, `inspect`, `search`, `compare` | consultas específicas. `music --reaper` exporta marcadores e MIDI |
| `ops [grupo]`, `run OPERAÇÃO [JSON]` | lista e executa qualquer operação registrada |
| `cache status`, `cache clean [--all]` | status do cache. Limpeza LRU até `cache_limit_gb`, ou tudo com `--all` |
| `models list`, `models install [nomes/all/demucs]` | catálogo e instalação de modelos |
| `jobs list/show/cancel/resume ID` | fila de tarefas |
| `capabilities [--test]` | o que funciona. `--test` roda testes reais de cada integração |
| `plugins` | plugins de áudio e programas encontrados |
| `backup`, `restore [nome]` | copia `studio.db` e `config.toml`. Sem nome, `restore` lista os backups |
| `install [--no-clients] [--no-models]` | executa `scripts/install.sh` |
| `repair` | reinstala sem clientes e sem modelos, e roda `capabilities --test` |
| `update [--yes]` | executa `scripts/update.sh` |
| `uninstall [--no-clients] [--yes] [--purge]` | executa `scripts/uninstall.sh` |
| `serve [--http] [--port 8765]` | servidor MCP. Padrão: stdio. `--http` escuta só em 127.0.0.1, com token |
| `dashboard [--port 8766] [--no-browser]` | painel web local |
| `benchmark` | executa `benchmarks/benchmark.py` |
| `version` | mostra a versão |

Scripts auxiliares: `scripts/backup_configs.sh` copia as configurações dos clientes.
`scripts/restore_configs.sh [pasta]` restaura essa cópia (padrão: a mais recente). Pede confirmação.
