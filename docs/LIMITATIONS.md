# Estado real e limitações

✅ validado de ponta a ponta · 🟡 parcial · 🔵 opcional · 🔴 bloqueado

| área | estado | o que foi verificado e o que falta |
|---|---|---|
| Servidor MCP (STDIO e HTTP local) | ✅ | clientes de teste, quatro ao mesmo tempo |
| Claude Code | ✅ | conectado |
| Claude Desktop, Codex | 🟡 | registrados, e o comando registrado responde ao protocolo; falta uso real dentro dos aplicativos |
| Metadados, quadros, cortes, fades, texto na tela | ✅ | mídia sintética com gabarito e vídeos reais |
| Dissoluções e movimento de câmera | 🟡 | heurísticas medidas só em vídeo sintético; acurácia em vídeo real não medida |
| Transcrição | ✅ | vozes sintéticas, com ruído e silêncio; voz humana real e sotaques não avaliados |
| Falantes | 🟡 | a separação é estimativa; testada com poucos falantes |
| Objetos, rostos, pose, ambiente | 🟡 | conferidos em poucas fotos públicas; sem medida de acurácia em conjunto grande |
| BPM, tom, acordes | 🟡 | material simples; a oitava do andamento ainda pode sair pela metade ou em dobro; música densa é menos precisa |
| Melodia | 🟡 | só linha monofônica |
| Compasso, estrutura, gênero, instrumentos | 🟡 | estimativas, sem gabarito |
| Estilo a partir de referência | ✅ | ritmo reproduzido em outra mídia; copia técnica, não conteúdo |
| Memória criativa | ✅ | preferência aplicada em projeto novo, sem vazar entre domínios |
| Montagem, legendas, revisão, correção | ✅ | cenários 3, 8, 11 e 12 |
| REAPER, via SONORA | ✅ | projeto reaberto com faixas e notas; a qualidade musical só pode ser julgada ouvindo |
| Blender | ✅ | render, `.blend` reaberto, alfa, EXR e GLB |
| Peças gráficas | ✅ | margens, contraste e sobreposição medidos |
| Remotion | 🟡 | três modelos, sem áudio |
| Natron | 🟡 | grafo fixo, só CPU |
| Narração | 🟡 | vozes prontas; sem clonagem de voz |
| OTIO, MLT, EDL, `.kdenlive` | ✅ | abertos pelas bibliotecas e pelo `melt` |
| Interface do Kdenlive | 🟡 | abertura no próprio programa não confirmada |
| DaVinci Resolve | 🟡 | entrega gerada e conferida; o script ainda não foi executado dentro do Resolve |
| Descrição de cena por modelo local | 🔵 | precisa de um modelo de visão no Ollama |
| Separação de fontes (Demucs) | 🔵 | instalação à parte, em CPU |

## Limites conhecidos

**Medições em material sintético** (nada aqui mede fala humana, vídeo real ou pessoas)
- Cortes: 6 de 6 sem falsos, a 24, 30 e 60 fps. Dissoluções: 2 de 3 no conjunto retido, com 1 falsa a 24 fps. Uma dissolução curta que sai de um plano em pan passa despercebida.
- Transcrição em pt-BR, duas vozes sintéticas: erro por palavra de 3,5% sem ruído e 6,1% com ruído a 0 dB.
- BPM no conjunto retido: 4 de 6 a até 2% do valor. No conjunto inédito de oitava: 7 de 13 certos (nos 8 erros de metade ou dobro de todos os conjuntos, `alternative` traz o andamento certo; `ambiguous` avisa) (136 e 156 pela metade, 67 e 88 em dobro, 63 e 83 erram por razão 4:3). Só material sintético.
- A linha melódica não é recuperada em mixagem densa.
- `measure_av_sync` recuperou atrasos e deriva introduzidos com erro de até um quadro. Sem marcadores (clarão com bipe ou palma), não mede.
- A melhora do `track_objects` em cruzamentos foi medida só com detecções injetadas.
- Versões de música foram conferidas só com som sintético. Ninguém as avaliou de ouvido.

**Funções novas da 5.0.0**
- `find_highlights` trabalha com arquivos gravados. Não há evento ao vivo nem conexão com OBS.
- As regras de termos obrigatórios e proibidos do briefing valem só sobre a fala transcrita.
- A localização (en/es) não traduz: usa traduções fornecidas. A locução é sintética.
- A restauração trata um trecho de áudio, de forma conservadora, e informa medidas de antes e depois.
- A comparação de `metrics` é observacional: descreve associação, não causa.
- Os papéis do pacote de revisão são uma simulação local, sem autenticação.
- A renderização segmentada é uma simulação local, desligada por padrão e mais lenta que o render comum no computador de teste.
- Extensões não têm sandbox. Veja [SECURITY.md](SECURITY.md).

**Edição e exportação**
- Nos projetos do Kdenlive, o zoom animado, a estabilização e o tratamento de cor (`look`) ficam só no render; o enquadramento
  (`cover`, `contain`, `blur`) vai no projeto. O formato `mlt` simples não leva o enquadramento.
- Para renderizar um projeto com `melt` numa máquina sem tela, defina `DISPLAY=:0 QT_QPA_PLATFORM=offscreen`. Sem isso o MLT desliga
  as transformações e grava uma imagem errada sem acusar erro.
- A voz `natural` leva várias vezes mais tempo que a padrão, sobretudo sem GPU. A escolha das tomadas usa transcrição e
  altura medida; ninguém julgou ainda como ela soa.
- A conferência de preço na fala é heurística e em português. Em 200 frases reservadas, escritas sem ver a regra e medidas uma única
  vez, acertou 176 (88%): aceitou 8 de 97 valores que não eram o preço e pediu revisão sem necessidade em 16 de 103. A rc3 fez 158,
  25 e 17 no mesmo conjunto. "R$ 49,90 em 12 vezes" é lido como preço total. Não calcula custo total, juros nem taxas, e não
  substitui a conferência de uma pessoa: nenhuma peça é aprovada sozinha.
- Texto na tela por menos de 0,5 s é lido quando a cena está parada. Em cena agitada vale a amostragem comum e ele pode passar.
  Acima de 15 minutos por análise, só a amostragem comum.
- A leitura da tela da peça pronta usa um quadro por cena. O que o OCR não leu fica como não verificado.
- As pronúncias padrão foram escolhidas por transcrição automática. Corrija com `pronunciation` o que soar errado.
- O formato `kdenlive` aponta para os arquivos originais. O `pacote` copia a mídia para a pasta do projeto e ocupa o espaço correspondente.
- Legendas animadas, mixagem fina e efeitos ficam no render. Os editores recebem cortes, áudio, marcadores e o que cada formato aceita.
- A conversão de SDR para HDR não cria detalhes que não existem na imagem.
- O projeto do Natron depende da pasta `_media/` ao lado dele. O recorte por cor precisa de fundo realmente verde.

**Blender**
- Física e partículas não entram na exportação para GLB, OBJ ou FBX.
- `.blend` de terceiros abre com scripts desligados, mas sem isolamento do sistema.

**Revisão automática**
- A medida de contraste oscila quando o texto tem contorno e o fundo é da mesma cor. Pode acusar um texto legível.

**Design**
- A validação não mede texto convertido em contorno. Em SVG de terceiros, gradientes e texto podem mudar entre programas.

**Análise**
- Áudio é analisado em blocos de até 1 h e música até 15 min. Vídeos acima de 15 min não usam `deep` no modo auto.
- `max_memory_mb` é uma estimativa por etapa, não um limite imposto pelo sistema.
- O detector de objetos conhece 80 classes e não reconhece marcas. O modo forense aponta falhas técnicas e não prova autenticidade.

**DaVinci Resolve**
- O controle externo só é configurável na edição Studio. Na gratuita, o usuário cola uma linha no Console.
- A mídia é convertida para DNxHR/PCM, que ocupa bastante espaço (cerca de 20 MB por segundo em Full HD).

**Decisão criativa**
- A direção segue regras. O texto e o gosto dependem do modelo do cliente e do usuário. Nota 100 na revisão quer dizer "sem
  defeito técnico medido", não "vídeo bom".

O que cada formato de exportação leva e perde em relação ao render: [EXPORTS.md](EXPORTS.md).
