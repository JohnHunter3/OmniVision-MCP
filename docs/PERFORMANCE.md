# Desempenho

Números medidos em [BENCHMARKS.md](BENCHMARKS.md). A tabela dos modos está em [CONFIGURATION.md](CONFIGURATION.md).

## Escolha do modo

| situação | modo |
|---|---|
| Pouca memória, jogo aberto ou só uma olhada | `economy` |
| Rascunho | `quick` |
| Uso normal | `standard` |
| Vídeo curto que exige detalhe | `deep` |
| Entrega final para cliente | `professional` |

```bash
OMNIVISION_PERFORMANCE_MODE=economy omnivision analyze video.mp4
```

Ou `performance_mode = "economy"` em `~/.config/omnivision/config.toml`.

## Como o programa se protege

- Uma tarefa pesada por vez, somando todos os clientes.
- A GPU só é usada com VRAM livre e temperatura dentro do limite. Se falhar, a CPU assume.
- Análise e mixagem conferem a memória livre. A análise pula a etapa que não cabe e avisa; a mixagem recusa.
- Toda gravação confere o espaço livre em disco.
- Cancelar uma tarefa encerra os programas que ela abriu.

## Como gastar menos

- **Repita sem medo.** Uma análise repetida volta do cache em menos de meio segundo.
- **Prévia antes do final.** Os trechos prontos são aproveitados quando a configuração é a mesma.
- **Peça um trecho** de vídeos longos, com `start_time` e `end_time`.
- **Tokens:** a análise devolve um resumo de cerca de 2.600 caracteres. O detalhe fica em disco e sai por página ou campo.
- `omnivision cache status` mostra o uso; `omnivision cache clean` volta ao limite configurado.
