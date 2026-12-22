# OmniVision MCP

Estúdio audiovisual local para o seu assistente de IA. Ele analisa vídeos, áudios e imagens, aprende o estilo de uma referência,
monta e legenda vídeos, cria peças gráficas, animações e música, revisa o próprio resultado e entrega projetos editáveis.

Tudo roda no computador. Nenhuma mídia vai para a nuvem, nenhuma chave de API é necessária e os originais nunca são alterados.

## Como usar

No Claude Code, no Claude Desktop ou no Codex, peça com suas palavras:

| você diz | o que acontece |
|---|---|
| "Analise este vídeo: ~/Videos/reel.mp4" | cortes, fala, texto na tela, som, cor e ritmo numa linha do tempo |
| "Em que momento aparece o preço?" | o instante exato, com o quadro |
| "Faça um Reel de 20 segundos com estes arquivos, no estilo desta referência" | vídeo final, revisão técnica e projeto editável |
| "Corte este vídeo longo em três curtos com legenda" | três projetos independentes, enquadrados no rosto |
| "Troque a segunda cena e deixe a legenda menor" | nova versão da edição; a anterior continua salva |
| "Crie um carrossel de cinco páginas sobre reserva de emergência" | SVG editável e PNG, com contraste e margens conferidos |
| "Anime este título em 3D" | render do Blender e o `.blend` |
| "Componha uma trilha lo-fi de 30 segundos" | projeto do REAPER, MIDI e master |
| "Não gostei do glitch, nunca mais use" | vale para os próximos projetos |

Pedidos demorados vão para uma fila. Pergunte "como está o vídeo?" para acompanhar.

### No terminal

```bash
omnivision doctor                              # confere a instalação
omnivision analyze video.mp4                   # análise com resumo
omnivision transcribe video.mp4 --export srt
omnivision ops edit                            # operações de um grupo
omnivision run create_thumbnail '{"title": "3 erros que custam caro"}'
omnivision run repurpose '{"path": "podcast.mp4", "count": 3, "target_s": 30}'
omnivision jobs list
omnivision capabilities --test                 # testa cada programa de verdade
omnivision dashboard                           # painel no navegador, só neste computador
```

Os projetos ficam em `~/OmniVision-Studio/Projects/`. Mais receitas em [Fluxos](docs/WORKFLOWS.md).

## Instalar

```bash
git clone https://github.com/JohnHunter3/OmniVision-MCP ~/Projects/OmniVision-MCP
~/Projects/OmniVision-MCP/scripts/install.sh
```

Precisa de Linux, FFmpeg e `uv`. Blender, REAPER com SONORA, Krita, Inkscape, Remotion e Natron são opcionais: sem eles, só as áreas
correspondentes ficam indisponíveis. Reinicie os aplicativos depois de instalar. Detalhes em [Instalação](docs/INSTALLATION.md).

## Desempenho

Num Reel de 20 s em 1080x1920, com i5-10300H e GTX 1650: 21 s na primeira análise e menos de meio segundo na repetição.
Veja os [benchmarks](docs/BENCHMARKS.md).

## O que ainda não faz

Não clona vozes, não gera vídeo por IA e não controla o DaVinci Resolve gratuito diretamente (entrega os arquivos e um script). Uma nota
100 na revisão quer dizer "sem defeito técnico medido"; o gosto continua sendo seu. Lista completa em
[Limitações](docs/LIMITATIONS.md).

## Documentação

- **Usar:** [Fluxos](docs/WORKFLOWS.md) · [Ferramentas](docs/MCP_TOOLS.md) · [Memória criativa](docs/CREATIVE_MEMORY.md) · [Clientes MCP](docs/MCP_CLIENTS.md)
- **Configurar:** [Instalação](docs/INSTALLATION.md) · [Configuração](docs/CONFIGURATION.md) · [Desempenho](docs/PERFORMANCE.md) · [Problemas](docs/TROUBLESHOOTING.md)
- **Entender:** [Arquitetura](docs/ARCHITECTURE.md) · [Integrações](docs/INTEGRATIONS.md) · [Modelos](docs/MODEL_CATALOG.md) · [Plugins](docs/PLUGIN_CATALOG.md)
- **Confiar:** [Segurança](docs/SECURITY.md) · [Privacidade](docs/PRIVACY.md) · [Licenças](docs/THIRD_PARTY_LICENSES.md) · [Limitações](docs/LIMITATIONS.md) · [Testes](TEST_RESULTS.md)
- **Projeto:** [Mudanças](CHANGELOG.md) · [Tarefas](TASKS.md) · [Roadmap](ROADMAP.md) · [Decisões](DECISIONS.md)

Licença MIT.
