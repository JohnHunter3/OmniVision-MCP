# Benchmarks

Máquina: CachyOS, i5-10300H, GTX 1650 4 GB, 16 GB RAM. Medições de 2026-12-22 com outros programas abertos, inclusive a Steam
(carga do sistema entre 6 e 20). Compare as proporções; os segundos variam com o uso do computador.

## 1.0.0 against 1.1.0 (2026-12-29)

`python benchmarks/benchmark.py --seconds 15 60 300 --modes quick standard`, run twice: first with `PYTHONPATH` pointing to a
1.0.0 checkout, then with 1.1.0. Synthetic 1080x1920 video with speech and cuts, empty cache then warm. i5-10300H, GTX 1650 4 GB,
16 GB RAM, other programs open (load average 8.7 and 10.8). Raw data: `benchmarks/results-1.0.0.json` and `results-1.1.0.json`.

| video, mode | 1.0.0 cold | 1.1.0 cold | CPU s | peak RAM MB | extra VRAM MB | warm |
|---|---|---|---|---|---|---|
| 15 s quick | 4.1 s | 2.9 s | 8 / 8 | 224 / 220 | 0 / 0 | 0.6 / 0.5 s |
| 15 s standard | 37.8 s | 45.6 s | 53 / 54 | 811 / 812 | 2027 / 908 | 0.7 / 0.7 s |
| 60 s quick | 8.8 s | 8.2 s | 24 / 24 | 224 / 221 | 0 / 0 | 0.6 / 0.5 s |
| 60 s standard | 64.9 s | 61.7 s | 127 / 124 | 853 / 848 | 2085 / 846 | 0.8 / 0.6 s |
| 5 min quick | 36.5 s | 39.3 s | 113 / 118 | 268 / 257 | 46 / 62 | 0.6 / 0.5 s |
| 5 min standard | 415 s | 201 s | 1442 / 516 | 1203 / 802 | 51 / 800 | 0.7 / 0.6 s |

**These runs do not isolate a version effect.** The differences come from the machine: in the 1.0.0 run of
the 5-minute standard case the GPU had too little free memory and transcription ran on the CPU (about 50 MB of extra VRAM), which
explains the doubled time. Output sizes match in all six cases. A quality comparison requires checking content and timestamps against labelled examples.

Server import (`import omnivision.server`) takes about 1.2 to 1.4 s, mostly the MCP SDK.

## 0.1.0 contra a versão atual

`scripts/benchmark_compare.py`: Reel de 20 s, 1080x1920, modo `standard`, cache vazio e depois cheio.

| | 0.1.0 | atual |
|---|---|---|
| Primeira análise | 33,1 s | **20,8 s** |
| Tempo de CPU | 138,6 s | **91,1 s** |
| Pico de RAM | 703 MB | **547 MB** |
| VRAM extra | 0 MB | 44 MB |
| Repetição (processo inteiro) | 0,4 s | 0,4 s |
| Cache em disco | 0,5 MB | 0,5 MB |
| Resumo enviado ao modelo | 2.632 caracteres | 2.657 caracteres |

A maior parte do ganho vem da leitura de texto na tela: a cada 0,5 s de vídeo, caiu de 41,2 s para 21,6 s no mesmo arquivo.

## Render por modo

Montagem de 11 s, 1080x1920. A prévia usa CPU e o final usa NVENC.

| modo | prévia | final | pico de RAM no final | arquivo final |
|---|---|---|---|---|
| `economy` | 6,9 s (360x640) | 9,0 s | 612 MB | 8,6 MB |
| `standard` | 7,7 s (540x960) | 3,0 s * | 747 MB | 12,2 MB |
| `professional` | 8,7 s (720x1280) | 3,6 s * | 1.113 MB | 17,1 MB |

\* Aproveitou trechos já renderizados pelo modo anterior. O tempo sem reaproveitamento é próximo do `economy`. Renderizar de novo
sem mudanças leva de 1,6 a 3,4 s.

## Contexto do modelo

| item | tamanho |
|---|---|
| Esquema das 15 ferramentas | 7.239 caracteres |
| Instruções do servidor | 951 caracteres |
| Resumo de uma análise | cerca de 2.600 caracteres (perto de 650 tokens, estimativa) |

As 190 operações não entram no esquema. O modelo consulta só o grupo de que precisa.

## Acurácia, falhas e recuperação

Medidas pelos 12 cenários de `scripts/validate.py`. Resultados em [../TEST_RESULTS.md](../TEST_RESULTS.md).

## Medição da 0.1.0 por modo

Vídeo sintético de 60 s, 1080x1920 (`scripts/benchmark.sh`), feito na versão 0.1.0 e não repetido depois.

| modo | 1ª vez | CPU | pico de RAM | VRAM extra | com cache |
|---|---|---|---|---|---|
| quick | 9,8 s | 22,4 s | 216 MB | 2 MB | 0,36 s |
| standard | 55,8 s | 127,7 s | 850 MB | 828 MB | 0,36 s |
| deep | 116,2 s | 323,6 s | 1.225 MB | 840 MB | 0,36 s |

## Não medido

Uso percentual da GPU por operação e consumo de energia.
