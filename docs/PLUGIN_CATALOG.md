# Catálogo de plugins

Duas fontes: os plugins de áudio encontrados nas pastas padrão, e o catálogo de instrumentos do
SONORA, usado pelo estúdio musical. O primeiro é lido em `src/omnivision/capabilities.py`
(`list_plugins`). O segundo, em `src/omnivision/music_studio.py` e `bridges/sonora_bridge.py`.

## Formatos detectados (`list_plugins`)

Só entram arquivos legíveis (`os.access`). A lista de nomes é cortada em 60 itens. A contagem
é total.

| formato | pastas procuradas | o que conta |
|---|---|---|
| LV2 | `~/.lv2`, `/usr/lib/lv2`, `/usr/local/lib/lv2` | pastas `*.lv2` (nomes únicos) |
| VST2 | `~/.vst`, `/usr/lib/vst`, `/usr/local/lib/vst` | `*.so`, em qualquer subpasta (nomes únicos) |
| VST3 | as mesmas pastas, com a pasta do formato | `*.vst3` (nomes únicos) |
| CLAP | `~/.clap`, `/usr/lib/clap`, `/usr/local/lib/clap` | `*.clap` (nomes únicos) |
| JSFX | `~/.config/REAPER/Effects` | arquivos sem extensão ou `.jsfx` (arquivos, não nomes) |

## Medição nesta máquina

Comando: `.venv/bin/omnivision plugins`, em 2026-12-22. Os números mudam com a instalação.

| formato | encontrados |
|---|---|
| LV2 | 193 |
| VST2 | 9 |
| VST3 | 60 |
| CLAP | 0 |
| JSFX | 219 |

O mesmo comando também lista os programas externos de `capabilities.py` (`PROGRAMS`). Nesta
máquina, todos têm caminho encontrado. Isso não quer dizer que funcionam. Só `capabilities --test`
confirma (ver `INTEGRATIONS.md`).

## Como o estúdio musical escolhe instrumentos

O pedido passa por `create_music_project`, em `music_studio.py`. A escolha de timbre é feita pelo
SONORA, num processo separado, pelo `sonora_bridge.py`. Ordem:

1. **Gênero**: o bridge tem uma receita por gênero (BPM, modo, progressões, papéis e buscas
   padrão). Também tem a lista de gêneros que só têm perfil (`genres`).
2. **Instrumento fixo**: se `instruments` traz o papel, esse nome é usado. O nome precisa existir
   no catálogo. Caso contrário, o pedido falha com "instrumento fora do catálogo".
3. **Lista por papel**: uma busca que começa com `=` traz nomes em ordem de preferência
   (`=Nome1|Nome2`). Quem apareceu nas músicas recentes perde pontos.
4. **Busca**: as demais buscas usam o catálogo, com o perfil do gênero e o papel. Os resultados
   vêm ordenados pelo som medido, pelo gênero, pelas preferências e pela repetição recente
   (`search_instruments`).
5. **Filtros**: baixo e 808 precisam alcançar a nota 36 ou abaixo. Presets chamados "Init" são
   descartados, porque são o som vazio de fábrica. Instrumento já usado em outro papel da mesma
   música só entra se não houver alternativa.
6. **Desempate**: entre os candidatos com pontuação até 0,6 abaixo do melhor, a escolha usa
   `seed`. A bateria sempre pega o primeiro.
7. **Registro**: com `register=true`, a paleta vai para o histórico do estúdio. O SONORA recusa
   repetir uma paleta já registrada e informa o motivo.

Status do catálogo (`plugin_catalog`):

- `medido` e `medido_parcial`: "validado (som medido)". Só esses entram nas listas `=`.
- `sob_demanda`: aparece no fim da lista.
- Os demais: "existe no plugin, ainda não medido".

Cada escolha guarda o motivo (`why`) e até três alternativas (`alternatives`) no resultado do
bridge.

Sem o SONORA instalado (`sonora_dir`), há gêneros e MIDI do próprio OmniVision (notas, sem áudio nem instrumentos); projeto,
timbres, mixagem, master e render não. A análise musical de
`analyze_music` não precisa dele.
