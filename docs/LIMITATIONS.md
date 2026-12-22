# Estado real e limitações

✅ validado de ponta a ponta · 🟡 parcial · 🔵 opcional · 🔴 bloqueado

| área | estado | o que foi verificado e o que falta |
|---|---|---|
| Servidor MCP (STDIO e HTTP local) | ✅ | clientes de teste, quatro ao mesmo tempo |
| Claude Code | ✅ | conectado |
| Claude Desktop, Codex | 🟡 | registrados, e o comando registrado responde ao protocolo; falta uso real dentro dos aplicativos |
| Metadados, quadros, cortes, fades, texto na tela | ✅ | mídia sintética com gabarito e vídeos reais |
| Dissoluções e movimento de câmera | 🟡 | heurísticas; acurácia não medida em vídeo real |
| Transcrição | ✅ | voz sintética com música ao fundo; voz humana real não avaliada |
| Falantes | 🟡 | a separação é estimativa; testada com poucos falantes |
| Objetos, rostos, pose, ambiente | 🟡 | conferidos em poucas fotos públicas; sem medida de acurácia em conjunto grande |
| BPM, tom, acordes | ✅ | material simples; música densa é menos precisa |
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

**Edição e exportação**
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
