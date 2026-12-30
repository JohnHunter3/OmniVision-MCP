# Contributing to OmniVision MCP

[English](#first-contribution) · [Português do Brasil](#como-contribuir)

## First contribution

You can start with a six-second clip. Follow the [Linux quick start](README.md#try-the-demo), then compare your results with the [reference JSON](examples/flight-board.json). Check the two cut times and the three phrases. The cache flag, analysis ID and OCR timestamps can differ.

- **Different result?** Search [existing issues](https://github.com/JohnHunter3/OmniVision-MCP/issues) first. Include your distribution, FFmpeg version, command, expected result and a small redacted output excerpt.
- **Improving a guide?** Test the instructions on your machine. Keep the two READMEs in sync if a user-facing step changes.
- **Working on detection?** A synthetic fixture with a known edit time helps reproduce failures. Check [current limitations](docs/LIMITATIONS.md) before making an accuracy claim.

Keep personal footage, transcripts, tokens, local paths and full logs out of public reports. Use synthetic samples or media you have permission to share. For sensitive issues, use GitHub’s private vulnerability reporting option if enabled. Avoid publishing exploit details in an issue.

## Test a change

From the repository root after installation, with FFmpeg, DejaVu Sans and `espeak-ng` installed, run the relevant checks.

```bash
# Demo
bash -n examples/flight-board.sh
bash examples/flight-board.sh

# Focused video tests
.venv/bin/python -m pytest -q tests/test_core.py -k 'metadata or scene or ocr or frames'

# Full suite, including tests for optional integrations
.venv/bin/python -m pytest -q
```

Some tests depend on local programs or models. List skips, missing dependencies and any checks you could not run. For a performance change, include the hardware, clip duration, resolution and whether the cache was warm.

Setup, checks and review criteria: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md). Ideas to work on:
[docs/community/CONTRIBUTION_IDEAS.md](docs/community/CONTRIBUTION_IDEAS.md). By participating you accept the
[code of conduct](CODE_OF_CONDUCT.md).

## Submit a pull request

Fork the project, branch from `main` and keep the change focused. Include a regression test for a bug fix when possible. Explain how to reproduce the difference and link the issue if there is one. Leave generated media, model weights, credentials and machine-specific settings out of the commit.

## Como contribuir

Aceitamos sugestões, relatos e pull requests em português. Comece pelo [teste no Linux](README.pt-BR.md#teste-no-linux) e compare o resultado com o [JSON de referência](examples/flight-board.json). Confira os dois cortes e os três textos. O identificador, o cache e os tempos de OCR podem variar.

1. Procure um [relato existente](https://github.com/JohnHunter3/OmniVision-MCP/issues) antes de abrir outro. Inclua distribuição, versão do FFmpeg, comando e resultado esperado e observado.
2. Prefira exemplos sintéticos. Remova dados pessoais, caminhos locais, credenciais e transcrições privadas. Evite publicar detalhes de falhas de segurança em issues públicas.
3. Para alterar o código, faça um fork e crie uma branch a partir de `main`. Inclua um teste de regressão quando possível. Mantenha os dois READMEs alinhados ao alterar os passos de uso.
4. Rode os [testes relevantes](#test-a-change) na raiz do projeto. A suíte usa `espeak-ng` e pode depender de programas e modelos opcionais.
5. Descreva no pull request o que mudou, como reproduzir e quais testes passaram ou foram pulados. Em medições de desempenho, informe máquina, duração, resolução e uso de cache.
