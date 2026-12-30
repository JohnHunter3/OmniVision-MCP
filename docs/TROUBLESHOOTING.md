# Solução de problemas

Comece por `omnivision doctor`. O log fica em `~/.local/share/omnivision/omnivision.log`.
Erros esperados aparecem com a mensagem abaixo. Erros inesperados ficam no log.

## Mensagens de erro

| mensagem (ou início) | causa | solução |
|---|---|---|
| `Dependência ausente: <programa>. Rode 'omnivision doctor'.` | o programa não está no PATH | instale o programa pelo gerenciador de pacotes e rode `doctor` |
| `Modelo '<nome>' não instalado. Rode: omnivision models install <nome>` | o modelo não foi baixado | rode o comando da mensagem. `models list` mostra o que falta |
| `Fora dos diretórios autorizados (allowed_dirs): <caminho>` | o arquivo está fora de `allowed_dirs` (padrão: pasta pessoal e `/tmp`) | copie o arquivo para uma pasta permitida ou inclua a pasta em `allowed_dirs` |
| `Diretório bloqueado por segurança: <pasta>` | a pasta está em `denied_dirs` (`.ssh`, `.gnupg`, `.aws` etc.) | não há ajuste recomendado. Mova o arquivo |
| `Saída fora das pastas do OmniVision: <caminho>` | o destino não está em `studio_dir`, `data_dir` ou `cache_dir` | use um projeto (`project`) ou deixe o OmniVision escolher o destino |
| `Espaço em disco insuficiente: X GB livres` | menos que `min_free_disk_gb` livres | libere espaço ou rode `cache clean` |
| `Arquivo acima do limite de N GB` | arquivo maior que `max_file_gb` | aumente `max_file_gb` ou analise um trecho (`--start`/`--end` na CLI, `start_time`/`end_time` no MCP) |
| `Arquivo vazio` / `Somente arquivos locais são aceitos` | arquivo com 0 byte, ou caminho com `://` | informe um arquivo local não vazio |
| `Já existe um projeto '<nome>'.` | a pasta do projeto já existe | use outro nome, ou abra o existente com `list_projects` |
| `Projeto não encontrado: <nome>. Use list_projects.` | nome errado ou projeto arquivado | confira com `list_projects`. Arquivados ficam em `Archive/` |
| `Projeto criado por uma versão mais nova do OmniVision.` | o `project.json` tem schema mais novo | atualize o OmniVision (`omnivision update`) |
| `O banco foi criado por uma versão mais nova do OmniVision.` | `studio.db` é de versão mais nova | atualize o OmniVision. Não rode uma versão antiga sobre ele |
| `Blender não encontrado.` | sem Blender em `/opt/blender-*` nem no PATH | instale o Blender ou rode `doctor` |
| `Nenhum navegador para o Remotion (...)` | sem Chromium, Chrome ou chrome-headless-shell | instale o Chromium pelo gerenciador de pacotes. O OmniVision não baixa navegador |
| `Natron não encontrado (flatpak fr.natron.Natron).` | Natron não está instalado no Flatpak | instale o Natron pelo Flatpak |
| `SONORA não encontrado em <pasta>` | `sonora_dir` errado ou SONORA ausente | ajuste `sonora_dir`. Análise, gêneros e MIDI funcionam sem ele |
| `O SONORA respondeu a '...' com um resultado inválido` | versão incompatível ou SONORA quebrado; a resposta não é aceita | rode `omnivision capabilities --test` e veja o log local |
| `... indisponível. ... Continuam disponíveis: ...` | falta um componente da operação | siga a correção citada; `omnivision capabilities --details` mostra todas |
| `O estúdio musical não terminou em N s` | a tarefa passou do tempo limite fixo da etapa | tente de novo. Se repetir, confira o log. Só o processo do SONORA é encerrado |
| `Tempo máximo de processamento excedido.` | a operação passou do prazo da chamada | use um trecho menor ou o modo `quick`/`economy` |
| `Modo de desempenho inválido: <nome>` | nome fora de `economy`, `quick`, `standard`, `deep`, `professional` | use um dos cinco nomes |

## Sem mensagem de erro

**GPU parece não ser usada, ou a análise ficou mais lenta.** A GPU só entra com VRAM livre acima de
`min_free_vram_mb`. Jogos, Blender ou outro programa podem ocupá-la. No whisper, se a GPU falhar
duas vezes, a transcrição segue na CPU e o log registra `whisper na GPU falhou de novo; usando CPU`.
No render, se o NVENC falhar (GPU ocupada ou sem memória), o encoder volta para CPU. Veja
`omnivision status`. Para forçar: `use_gpu = "always"` (ignora a VRAM livre).

**Análise sem transcrição, com a nota "Nenhuma fala detectada (VAD); transcrição não executada".**
O detector de voz (Silero VAD) não achou fala, e a transcrição não roda. Sem `whisper-cli` no PATH,
a transcrição fica indisponível. Confira com `models list` e `doctor`.

**Codex encerra a chamada longa.** `setup_clients.py` grava `tool_timeout_sec = 900` no bloco do
OmniVision em `~/.codex/config.toml`. Se o bloco não existir, rode `scripts/setup_clients.sh`.

**Cliente não lista a ferramenta.** Reinicie o aplicativo. No Claude Desktop, o registro só
aparece depois de reiniciar.

**Análise musical cai no meio (saída 139, sinal de falha de segmentação).** Causa: o cache de
compilação do numba (librosa) ficou corrompido. O numba grava o resultado em disco, e dois
processos gravando ao mesmo tempo corrompem o arquivo. Isso derruba o Python dali em diante.
Solução: apague a pasta do cache do numba e rode de novo.

```bash
rm -rf ~/.cache/omnivision/numba
```

A versão atual evita o problema. O numba usa uma pasta própria (`NUMBA_CACHE_DIR`, dentro do cache
do OmniVision) e uma trava: só um processo pesado roda por vez. Se a queda voltar, confira o log.

**Vídeo longo demora.** Analise um trecho (`--start`/`--end` na CLI, `start_time`/`end_time` no MCP),
ou use o modo `quick`.
