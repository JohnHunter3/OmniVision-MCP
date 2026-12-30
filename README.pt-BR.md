# OmniVision Unified

**OmniVision Unified** é um produto só: uma instalação, um servidor MCP, um diagnóstico. Os nomes do pacote, do comando e das ferramentas continuam `omnivision`.

[![Publicador verificado pela M8ven](https://m8ven.ai/badge/mcp/johnhunter3-omnivision-mcp-ms8hf6?v=af395b5dfec38e69a577157bf806c3ff&variant=verified)](https://m8ven.ai/mcp/johnhunter3-omnivision-mcp-ms8hf6?s=readme)

**Encontre uma frase na tela, confira o quadro exato e transforme o trecho em um vídeo legendado.** O OmniVision processa vídeo, áudio e imagens no Linux. Use o terminal ou conecte um assistente de IA pelo Model Context Protocol (MCP).

[English](README.md) · **Português do Brasil** · [Testar](#teste-no-linux) · [Conectar](#conecte-um-assistente) · [Contribuir](CONTRIBUTING.md#como-contribuir) · [MIT](LICENSE)

![Demonstração com três cenas nos segundos 0, 2 e 4. O OCR lê FLIGHT 42, GATE 07 e BOARDING.](docs/assets/flight-timeline.gif)

**Em que momento aparece o portão de embarque?** A cena muda aos 2,000 s. O primeiro quadro da amostra em que o reconhecimento de texto (OCR) lê `GATE 07` está em 2,875 s. Use a busca para localizar a cena e confira os quadros próximos para decidir onde cortar.

[Script da demonstração](examples/flight-board.sh) · [Resultado real em JSON](examples/flight-board.json) · [Versão 5.0.0](https://github.com/JohnHunter3/OmniVision-MCP/releases/tag/v5.0.0)

## Teste no Linux

Você precisa de Git, [uv](https://docs.astral.sh/uv/), FFmpeg com `ffprobe` e filtro `drawtext`, além de uma fonte como DejaVu Sans. O instalador usa Python 3.13. Para transcrever fala, instale também o `whisper-cli` do whisper.cpp. A demonstração é silenciosa e funciona sem GPU ou chave de API.

Escolha uma pasta onde possa manter o repositório. Os comandos abaixo criam um ambiente virtual e um link em `~/.local/bin/omnivision`. Eles pulam o registro nos clientes e o download do catálogo de modelos. A instalação dos pacotes e a primeira execução do OCR podem precisar de internet.

```bash
git clone https://github.com/JohnHunter3/OmniVision-MCP.git
cd OmniVision-MCP
./scripts/install.sh --no-clients --no-models
export PATH="$HOME/.local/bin:$PATH"
bash examples/flight-board.sh
```

O instalador termina com `doctor`. Se faltar o `whisper-cli`, o diagnóstico marca `FALTA` e retorna código 1. Se for a única pendência, a demonstração silenciosa funciona mesmo assim.

O script cria um vídeo de seis segundos em uma pasta nova dentro de `/tmp` e mostra o caminho. Procure **3 cenas**, **2 cortes** e **3 textos** no JSON. Os tempos do OCR podem variar.

## Instalar como pacote

O pacote **ainda não está no PyPI**. Instale direto do repositório:

```bash
uv tool install git+https://github.com/JohnHunter3/OmniVision-MCP
```

```bash
omnivision doctor
```

```bash
omnivision demo
```

`omnivision setup` mostra cada função com estado, motivo e próxima ação, o tamanho dos modelos que faltam e o disco livre, e só baixa
com a sua confirmação (`--yes` em scripts). Gêneros e MIDI funcionam em qualquer máquina; a produção completa também precisa de
SONORA e REAPER ([o que precisa de quê](docs/MUSIC.md)).

`pipx install` funciona do mesmo jeito. Requer Python 3.13, `ffmpeg` e `ffprobe`. Os modelos são baixados só quando você pede
(`omnivision models install all`). Depois disso, o uso é offline. Entradas nunca são alteradas; as saídas ficam em
`~/.cache/omnivision`, `~/.local/share/omnivision` e `~/OmniVision-Studio`.

## Conecte um assistente

Para baixar o catálogo de modelos, execute `./scripts/download_models.sh` (cerca de 0,9 GB, sem o Demucs). Para registrar apenas um cliente, escolha o comando correspondente e reinicie o aplicativo.

```bash
# Claude Code
claude mcp add --scope user omnivision -- "$HOME/.local/bin/omnivision" serve

# Codex
codex mcp add omnivision -- "$HOME/.local/bin/omnivision" serve
```

Para o Claude Desktop, consulte a [configuração manual em JSON](docs/MCP_CLIENTS.md). Se preferir configurar os clientes em conjunto, `./scripts/setup_clients.sh` salva um backup, registra o servidor e instala as skills. Na versão 1.0.0, o Claude Code confirmou a conexão. Codex e Claude Desktop passaram na verificação do protocolo e ainda precisam de validação dentro dos aplicativos.

**Privacidade.** O processamento de mídia é local. O cliente conectado pode enviar quadros, textos, transcrições e metadados ao provedor de IA. Para evitar esse envio, use apenas o terminal. Por padrão, o OmniVision aceita entradas da pasta pessoal e de `/tmp`, com algumas exclusões. [Veja como restringir o acesso](docs/CONFIGURATION.md).

## O que pedir ao assistente

| Pedido | Resultado esperado |
| --- | --- |
| “Encontre GATE 07 neste arquivo e mostre o quadro.” | Busca pelo texto e inspeção dos quadros próximos. |
| “Transcreva a entrevista e exporte as legendas em SRT.” | Transcrição com whisper.cpp e modelo local. |
| “Faça um Reel de 20 segundos com estes arquivos no ritmo da referência.” | Montagem, revisão e projeto editável. |
| “Corte este vídeo longo em três curtos com legenda.” | Três projetos separados. |
| “Troque a segunda cena e diminua a legenda.” | Uma nova versão que preserva a anterior. |
| “Crie um carrossel de cinco páginas sobre reserva de emergência.” | SVG editável e PNG com contraste e margens conferidos. |
| “Anime este título em 3D.” | Render do Blender e projeto `.blend`. |
| “Componha uma trilha lo-fi de 30 segundos.” | Projeto do REAPER, MIDI e master com o SONORA. |
| “Guarde minha preferência de evitar o efeito glitch.” | A preferência fica disponível para projetos futuros. |

Blender, REAPER com SONORA, Krita, Inkscape, Remotion e Natron são opcionais. Confira a disponibilidade com `omnivision capabilities --test`. Os pedidos demorados entram em uma fila. Pergunte pelo andamento ou use `omnivision jobs list`.

## No terminal

Substitua os arquivos pelos seus. Os projetos ficam em `~/OmniVision-Studio/Projects/`.

```bash
omnivision doctor
omnivision analyze video.mp4 --mode standard
omnivision search video.mp4 "GATE 07"
omnivision transcribe entrevista.mp4 --export srt
omnivision ops edit
omnivision run create_thumbnail '{"title": "3 erros que custam caro"}'
omnivision run repurpose '{"path": "podcast.mp4", "count": 3, "target_s": 30}'
omnivision jobs list
omnivision dashboard
```

## Novidades na 5.0.0

Estes recursos chegaram depois da 1.0.0. A lista completa está no [registro de mudanças](CHANGELOG.md).

- **Busca por perguntas.** `search_video` aceita perguntas em linguagem natural, inclusive "depois de X" e "antes de X", com trecho de tempo e páginas.
- **Sincronia de imagem e som.** `measure_av_sync` informa atraso e deriva. Precisa de marcadores de clarão com bipe ou de palma.
- **Prévia de MIDI.** `preview_midi` gera um WAV técnico simples, com faixas separadas se pedido, sem estúdio. Não é uma mixagem de produção.
- **Projeto portátil.** O formato de exportação `pacote` cria um projeto do Kdenlive com cópias da mídia e caminhos relativos, e a pasta pode ser movida.
- **Cortes de fala mais seguros.** Frases que diferem em negação, preço ou condição são mantidas. O reenquadramento usa margens desfocadas quando o recorte esconderia rostos, produto ou texto na tela.
- **Rastreamento e memória.** `track_objects` troca menos as identidades quando os alvos se cruzam e avisa quando `max_frames` o interrompe. Uma exceção de um projeto não vaza para as preferências gerais.
- **Download de modelos.** Um download interrompido continua quando o servidor confirma que o arquivo é o mesmo, e é recusado de início se faltar espaço.
- **Achar e cortar.** `search_content` busca nas fontes indexadas, com tempos. `find_highlights` propõe destaques de arquivos gravados. O painel ajusta cortes, corrige legendas e restaura versões.
- **Preço conferido.** Nas campanhas, o OmniVision separa preço, parcela, entrada, desconto e preço anterior na fala gravada, mostra o trecho e pede confirmação quando há dúvida. Em 200 frases inéditas acertou 88%, então confira todo preço antes de publicar.
- **Criar.** O briefing aceita conteúdo obrigatório, proibido e preservado. Também há versões comparáveis de música, `motion_sequence`, geradores locais opcionais, campanhas, versões em inglês e espanhol a partir de traduções que você fornece e restauração de áudio.
- **Compartilhar e estender.** Pacote de revisão portátil, importação local de métricas e extensões declarativas. Extensões **não têm sandbox**: habilite só código que você leu. Veja [Privacidade](docs/PRIVACY.md) e [Segurança](docs/SECURITY.md).

```bash
omnivision run measure_av_sync '{"path": "claquete.mp4"}'
omnivision run preview_midi '{"midi": "ideia.mid", "stems": true}'
omnivision run export_project '{"project": "meu-projeto", "formats": ["pacote"]}'
```

As novas medições usam só mídia sintética. Fala humana, vídeo real e pessoas não foram medidos. Alguns andamentos rápidos ainda saem pela metade (136 e 156 BPM no conjunto inédito) e alguns lentos sincopados saem em dobro (67 e 88 BPM); confira `alternative` e `ambiguous`. Uma dissolução curta que sai de um plano em pan pode passar despercebida. Veja [Limitações](docs/LIMITATIONS.md).

## Desempenho e limites

Em um vídeo de **20 segundos, 1080 × 1920**, a versão 1.0.0 levou **20,8 s** na primeira análise e **0,4 s** com cache, no modo padrão. O pico foi de **547 MB de RAM** em um i5-10300H com GTX 1650 de 4 GB e 16 GB de RAM no CachyOS. Esse [teste de desempenho](docs/BENCHMARKS.md) usou um vídeo diferente do exemplo do aeroporto.

O [relatório da versão 1.0.0](TEST_RESULTS.md) registra 161 testes aprovados e 12 cenários completos. A avaliação de fala usou vozes sintéticas. Separação de falantes e movimento de câmera são estimativas. O OmniVision não clona vozes, não gera vídeo a partir de texto e entrega arquivos e um script para o DaVinci Resolve gratuito.

## Como participar

Rode o exemplo em outra distribuição Linux. Se os cortes ou textos forem diferentes, [relate o resultado](https://github.com/JohnHunter3/OmniVision-MCP/issues/new/choose) com a versão do FFmpeg e os campos relevantes do JSON. Aceitamos contribuições em português e inglês. [Guia de contribuição](CONTRIBUTING.md#como-contribuir)

## Documentação

- **Usar** · [Fluxos](docs/WORKFLOWS.md) · [Ferramentas](docs/MCP_TOOLS.md) · [Memória criativa](docs/CREATIVE_MEMORY.md) · [Clientes MCP](docs/MCP_CLIENTS.md)
- **Configurar** · [Instalação](docs/INSTALLATION.md) · [Configuração](docs/CONFIGURATION.md) · [Desempenho](docs/PERFORMANCE.md) · [Problemas](docs/TROUBLESHOOTING.md)
- **Entender** · [Arquitetura](docs/ARCHITECTURE.md) · [Integrações](docs/INTEGRATIONS.md) · [Modelos](docs/MODEL_CATALOG.md) · [Plugins](docs/PLUGIN_CATALOG.md)
- **Confiar** · [Segurança](docs/SECURITY.md) · [Privacidade](docs/PRIVACY.md) · [Licenças](docs/THIRD_PARTY_LICENSES.md) · [Limitações](docs/LIMITATIONS.md) · [Testes](TEST_RESULTS.md)
- **Projeto** · [Mudanças](CHANGELOG.md) · [Tarefas](TASKS.md) · [Roadmap](ROADMAP.md) · [Decisões](DECISIONS.md)

Licença MIT.
