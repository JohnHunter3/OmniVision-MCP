# Integrações com programas externos

O OmniVision não traz nenhum programa. Ele chama o que está instalado. A lista de programas e
o caminho de cada um vêm de `PROGRAMS` e `program()` em `src/omnivision/capabilities.py`.

Teste de verdade: `omnivision capabilities --test` roda os testes de `TESTS`. Cada um codifica,
abre, converte ou renderiza algo pequeno. O resultado vai para `diagnostics.json`. Sem teste, o
status fica em "instalado". Os nomes da coluna "teste" são as chaves de `TESTS`.

| programa | para quê | teste (`TESTS`) | limites |
|---|---|---|---|
| FFmpeg / ffprobe | render, análise, conversão e metadados | `ffmpeg`: codifica 5 quadros H.264/AAC e lê de volta. `nvenc`: codifica com `h264_nvenc`, só com GPU | entradas de `ffmpeg_input` têm whitelist de protocolos. Algumas chamadas internas usam `-i` direto. Com NVENC falhando, o render volta para CPU |
| whisper.cpp (`whisper-cli`) | transcrição | sem teste próprio | precisa do binário e de um modelo `ggml`. Se a GPU falhar duas vezes, usa CPU |
| Blender | cenas 3D, motion graphics, render, exportação (glb, gltf, obj, fbx), `.blend` da timeline | `blender`: roda script em modo `-b` e lê a versão | usa a versão mais alta em `/opt/blender-*/blender`, senão o `blender` do PATH. `.blend` de terceiros abre com `--disable-autoexec` |
| OmniVision (embutido) | MIDI original por gênero: notas, sem áudio | testado | nada além do OmniVision |
| REAPER + SONORA | projetos `.rpp`, composição, mixagem, master, render por faixa, crítica | `reaper`: lê as faixas de um `.rpp` pelo REAPER, via SONORA | precisa do SONORA em `sonora_dir` (executável `sonora`). Sem ele, a criação musical não funciona. A análise musical funciona |
| Krita | design em camadas, `.kra` | `krita`: só `--version` | o `.kra` é gerado em modo headless. Se falhar, use `.ora`, que o Krita abre com as camadas |
| Inkscape | SVG para PNG, PDF e exportação por camadas | `inkscape`: converte um SVG de 20 px para PNG | usa `--actions` do Inkscape |
| MLT (`melt`) | timeline `.mlt` | `melt`: renderiza 10 quadros | gerado por `to_mlt`. Abre no melt, Shotcut e Kdenlive |
| Kdenlive | `.kdenlive` para edição manual | teste próprio (`tests/test_kdenlive_project.py`) | é o mesmo XML do `.mlt`, com outra extensão. O arquivo renderiza no `melt`. A abertura no próprio Kdenlive não foi confirmada: `kdenlive --render` sem tela não terminou em 100 s nesta máquina |
| OpenTimelineIO | `.otio` de exportação e importação de cortes simples | `opentimelineio`: grava e lê uma timeline | a importação lê só a primeira trilha de vídeo, como cortes |
| EDL | cortes para importação em outros editores | sem teste | gerado por `to_edl` e por `export_edit` |
| Remotion | 3 modelos de animação (`captions_pop`, `title_card`, `stat_counter`) | `remotion`: renderiza um quadro de `title_card` | precisa de `node`, do projeto em `remotion_dir/node_modules` e de Chromium. Sem áudio |
| Natron (Flatpak) | composição por nós: chroma key, correção, desfoque e transformação | `natron`: compõe e renderiza um quadro | grafo fixo, só CPU. Roda no sandbox do Flatpak, sem rede |
| Hunspell | ortografia nas legendas | `hunspell`: só `-v` | usado em `captions.py` |
| Node | runtime do Remotion | `node`: só `--version` | — |
| Ollama | descrição de cena (`describe_scene`) | sem teste | só com `ollama_vision_model`. A chamada vai para `ollama_url` |
| DaVinci Resolve | entrega para edição profissional: `export_project` com o formato `davinci` | sem teste no programa | gera uma pasta com a mídia usada em DNxHR/PCM, timeline `.otio`, legendas `.srt` e um script. O usuário abre o Resolve e cola a linha indicada em Workspace > Console > Py3. A API externa só é configurável na edição Studio, por isso o OmniVision não controla o Resolve. O script foi executado contra um objeto simulado, não dentro do Resolve |

## Detectados, sem uso no código

- `magick` (ImageMagick), `sox`, `fluidsynth` e `material-maker`: só aparecem em `PROGRAMS`.
  `capabilities` mostra se estão instalados. Nenhuma operação os chama.
- `espeak-ng`: só usado pelos testes (`tests/`).
- `kdenlive`: aparece como programa para edição manual. A integração é o `.kdenlive` gerado.

## Fora do escopo

- Não há integração com OBS Studio no código.
- As licenças desses programas estão em `THIRD_PARTY_LICENSES.md`.
