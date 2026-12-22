# Instalação

Requisitos: Linux, `ffmpeg`, `ffprobe`, `uv`; `whisper-cli` (whisper.cpp) para transcrição;
`espeak-ng` apenas para os testes.

```bash
scripts/install.sh                  # venv, dependências, modelos, clientes, doctor
scripts/install.sh --no-clients     # sem mexer em configurações
omnivision models install demucs    # opcional: separação de fontes (~1,1 GB)
```

O executável fica em `~/.local/bin/omnivision` (link para o `.venv` do repositório): não é preciso
ativar ambiente. Mover ou apagar o repositório quebra a instalação.

- Atualizar: `scripts/update.sh` (mostra os commits, pede confirmação, testa e reverte se falhar).
- Remover: `scripts/uninstall.sh` (`--purge` apaga cache, modelos e exportações).
- Backup/restauração das configurações: `scripts/backup_configs.sh`, `scripts/restore_configs.sh`.

## Configuração

`~/.config/omnivision/config.toml` ou variáveis `OMNIVISION_*` (ver `.env.example`):

```toml
allowed_dirs = ["/home/usuario", "/tmp"]
cache_limit_gb = 5
use_gpu = "auto"          # auto | never | always
min_free_vram_mb = 1200
```

A limpeza LRU roda com `omnivision cache clean`.
