# Configuração

## Ordem de leitura

1. Valor padrão do código (`Config` em `src/omnivision/core.py`).
2. Arquivo TOML: `$OMNIVISION_CONFIG` ou `~/.config/omnivision/config.toml`
   (com `XDG_CONFIG_HOME`, a pasta muda). Use o nome do campo, sem prefixo, em minúsculas.
3. Variável de ambiente `OMNIVISION_<CAMPO>`, em maiúsculas. Vence o TOML.

Listas (`allowed_dirs`, `denied_dirs`) aceitam uma string separada por `:` em variável de ambiente.
Caminhos aceitam `~`. Um valor de tipo errado gera erro ao carregar a configuração.
O `.env.example` na raiz do repositório traz exemplos.

```toml
allowed_dirs = ["~/Videos", "/tmp"]
cache_limit_gb = 5
use_gpu = "auto"          # auto | never | always
min_free_vram_mb = 1200
performance_mode = "standard"
```

```bash
OMNIVISION_CACHE_LIMIT_GB=8 omnivision cache status
```

## Campos

`~` é a pasta pessoal. `XDG_*` usa as variáveis do ambiente, se definidas.

| campo | padrão | significado |
|---|---|---|
| `cache_dir` | `~/.cache/omnivision` | cache descartável: índice, resultados, trechos de render, Numba |
| `data_dir` | `~/.local/share/omnivision` | dados persistentes: `studio.db`, modelos, exportações, backups, log |
| `allowed_dirs` | `[~, /tmp]` | únicas pastas de onde mídia pode ser lida |
| `denied_dirs` | `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.config/gh`, `~/.local/share/keyrings` | pastas bloqueadas, mesmo dentro de `allowed_dirs` |
| `max_file_gb` | `20.0` | arquivo de entrada maior que isso é recusado |
| `cache_limit_gb` | `5.0` | limite do cache para `cache clean` (LRU) |
| `timeout_s` | `3600` | tempo máximo de cada subprocesso |
| `whisper_model` | `""` | caminho do modelo ggml. Vazio: procura nas pastas de modelos conhecidas |
| `language` | `"auto"` | idioma da transcrição (código como `pt`) ou `auto` |
| `use_gpu` | `"auto"` | `auto` usa GPU só com VRAM livre; `never` desliga; `always` ignora a VRAM |
| `min_free_vram_mb` | `1200` | VRAM livre mínima para usar a GPU em `auto` |
| `threads` | `4` | threads de CPU para whisper, render e modelos ONNX |
| `ollama_url` | `http://127.0.0.1:11434` | endereço do Ollama (usado só com `ollama_vision_model`) |
| `ollama_vision_model` | `""` | modelo de visão para `describe_scene`. Vazio: desligado |
| `studio_dir` | `~/OmniVision-Studio` | pasta do estúdio: projetos, acervo, estilos, templates, exportações |
| `performance_mode` | `"standard"` | modo padrão de desempenho (tabela abaixo) |
| `min_free_disk_gb` | `3.0` | espaço livre mínimo antes de gravar uma saída |
| `max_gpu_temp_c` | `84` | acima dessa temperatura, o NVENC não é usado |
| `music_studio_dir` | `~/Music/Production` | estúdio musical local, repassado à ponte. O SONORA atual lê `~/Music/Production` direto e ignora outro caminho |
| `sonora_dir` | `~/Music/SONORA` | instalação do SONORA (executável `sonora` com permissão de execução). Sem ele, gêneros e MIDI continuam ([MUSIC.md](MUSIC.md)) |
| `remotion_dir` | `~/VideoStudio/remotion` | projeto Remotion com `node_modules` (somente leitura) |

## Modos de desempenho

Definidos em `MODES` de `src/omnivision/perf.py`. `performance_mode` escolhe o padrão.
O `analyze --mode` da CLI é outra escolha: aceita `auto`, `forensic` e não usa esses modos.

| modo | análise | prévia (px, lado maior) | preset x264 | CRF | NVENC | threads | quadros | ciclos | amostras |
|---|---|---|---|---|---|---|---|---|---|
| `economy` | quick | 640 | veryfast | 23 | p3 | 2 | 6 | 1 | 16 |
| `quick` | quick | 640 | veryfast | 21 | p4 | 4 | 8 | 1 | 16 |
| `standard` | standard | 960 | medium | 19 | p5 | 4 | 12 | 2 | 32 |
| `deep` | deep | 960 | medium | 18 | p6 | 6 | 16 | 3 | 64 |
| `professional` | deep | 1280 | slow | 16 | p7 | 6 | 16 | 3 | 128 |

Um modo inválido gera erro com a lista de opções.

## Pastas do estúdio

`studio_root()` em `src/omnivision/projects.py` cria estas pastas dentro de `studio_dir`:
`Projects`, `Assets`, `References`, `Styles`, `Templates`, `Exports`, `Archive`.

Cada projeto fica em `Projects/<nome-normalizado>/`, com:

- `project.json` (manifesto), `brief.json` (briefing) e `history.jsonl` (eventos).
- `versions/vNNN.json`: timeline salva. Restaurar cria uma nova versão; nada é apagado.
- `previews/`, `exports/`, `editable/`, `reports/`, `assets/`.

As mídias de origem são guardadas por caminho e hash. Não são copiadas para o projeto.
Projetos arquivados vão para `Archive/` (`archive_project`). Não é apagado nada.
