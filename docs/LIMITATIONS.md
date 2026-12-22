# Estado real e limitações

✅ validado por teste · 🟡 parcial · 🔵 opcional · 🔴 indisponível

| componente | estado | observação |
|---|---|---|
| Servidor MCP STDIO e HTTP local | ✅ | cliente MCP de teste |
| Metadados, quadros, cenas, fades, preto, congelamento | ✅ | mídia sintética |
| Dissoluções | 🟡 | heurística sem teste dedicado |
| Movimento de câmera | 🟡 | só o caso estático foi testado |
| OCR pt-BR e linha do tempo | ✅ | texto grande sintético; manuscrito/estilizado não testado |
| Transcrição, SRT, alinhamento | ✅ | testada com voz sintética; voz humana real não testada; VTT/TXT sem teste dedicado |
| Falantes | 🟡 | testado só com um falante |
| Medições de áudio, VAD, sons | ✅ | rótulos são probabilidades |
| BPM, tom, acordes | ✅ | em progressão sintética simples; música real é menos precisa |
| Compasso, downbeats, estrutura, gênero, instrumentos | 🟡 | estimativas sem verdade de referência |
| Separação de fontes (Demucs) | 🔵 ✅ | instalada; execução manual verificada, em CPU |
| Objetos e rastreamento | 🟡 | executa; acurácia não avaliada com imagens reais; rastreamento sem teste |
| Redes sociais | 🟡 | heurísticas editoriais, sem métricas de audiência |
| Exportações MLT, FFmpeg, Blender | ✅ | MLT via `melt`, Blender headless |
| EDL, REAPER (CSV/Lua/MIDI), Remotion JSON | 🟡 | arquivos gerados, não abertos nos programas |
| DaVinci Resolve | 🔴 | não instalado |
| Natron | 🔴 | instalado, sem integração própria |
| Descrição de cena por modelo local | 🔵 | sem modelo de visão instalado |
| Provedores externos | 🔵 | apenas ponto de extensão |
| Claude Code | ✅ | conectado |
| Claude Desktop, Codex | 🟡 | configurados; falta teste dentro do app |

Outras: áudio analisado em blocos de até 1 h; música até 15 min; vídeos acima de 15 min não usam
`deep` no modo auto; `max_memory_mb` é uma estimativa por etapa, não um limite imposto pelo sistema;
a detecção por classes COCO não reconhece marcas; o modo forense aponta falhas técnicas, não prova
autenticidade nem manipulação.
