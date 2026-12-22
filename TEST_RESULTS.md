# Resultados dos testes

Medidos em 2026-12-22 na 1.0.0. Máquina e desempenho em [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

## Suíte automática

`.venv/bin/python -m pytest -q -n 4 --dist worksteal` → **161 passaram**, 0 falharam, cerca de 4 min. A 0.1.0 tinha 39 testes.

## Os 12 cenários

`.venv/bin/python scripts/validate.py` → **12 de 12** numa única rodada, em pasta isolada.

| # | cenário | resultado medido | tempo |
|---|---|---|---|
| 1 | Reel com fala, música e legendas | fala transcrita com música ao fundo; legenda lida como estilo; resumo de cerca de 2.500 caracteres | 120 s |
| 2 | Técnica de uma referência em outra gravação | diferença de ritmo 0,0 com o estilo e 1,67 sem | 110 s |
| 3 | Legendas sincronizadas | 26 de 30 palavras; erro mediano de 0,036 s; 4 de 4 palavras na tela no instante falado | 45 s |
| 4 | Música original no REAPER | 9 faixas reabertas com as notas; −9,7 LUFS; pico real −1,3 dB; 100,1 BPM medidos para 100 | 93 s |
| 5 | Animação no Blender | quadros exatos; `.blend` reaberto; título lido por OCR | 28 s |
| 6 | Peça gráfica | nota 100; defeito plantado detectado | 5 s |
| 7 | Preferência em projeto novo | aplicada; outro domínio não foi afetado | 11 s |
| 8 | Defeitos plantados | nota subiu de 47 para 100; versão antiga preservada | 36 s |
| 9 | Quatro clientes MCP ao mesmo tempo | sem erro; mínimo de 7,3 GB de RAM livres; nenhum processo órfão | 28 s |
| 10 | Queda no meio e retomada | concluído; 2 de 4 trechos reaproveitados | 20 s |
| 11 | Vídeo longo em três cortes | três projetos em 1080x1920, sem repetição | 165 s |
| 12 | Do pedido à entrega | 64 s; nota 90, com um aviso de contraste | 64 s |

O aviso do cenário 12 aparece onde a legenda amarela passa sobre uma faixa amarela pura do vídeo de teste. O texto tem contorno
e continua legível. A prévia não acusou, porque a medida de contraste oscila nesse tipo de fundo.

## Conferido fora da suíte

- **Reel real** autorizado: metadados, texto na tela e estilo. Ele não tinha fala. Nada dele foi publicado.
- **Instalação isolada:** instalar, reinstalar, atualizar, reverter uma atualização quebrada, backup, restauração e remoção. A
  instalação principal não foi tocada.
- **Compatibilidade:** as 11 ferramentas e as 49 operações da 0.1.0 continuam disponíveis.
- **Programas:** `omnivision capabilities --test` com REAPER, narração, Remotion, Natron, Krita e Inkscape funcionando.
- **Foto pública:** rosto, direção do olhar, sorriso, enquadramento e objetos corretos.

## Falhas encontradas e tratadas

| falha | tratamento |
|---|---|
| Whisper abortou uma vez na GPU, com um jogo aberto | nova tentativa e, depois, CPU |
| Cache do numba corrompido por dois processos | cache próprio, trava e teste de concorrência |
| Atualização impossível sem os modelos instalados | testes dependentes são pulados |

## Não testado

- Uso dentro do Claude Desktop e do Codex.
- O script de entrega dentro do DaVinci Resolve. Sem tela, a API do Resolve não respondeu em 45 s.
- A abertura no próprio Kdenlive. Sem tela, ele não terminou em 100 s.
- Transcrição com voz humana e qualidade musical julgada por ouvido.

Mídia da suíte: toda sintética (`tests/synth.py`).
