# Privacidade e segurança

- Processamento local. Não existe no código cliente para provedor externo. A única rede usada é o
  download de modelos (por comando) e, se configurado, o Ollama em localhost.
- O modelo da IA cliente recebe o que as ferramentas devolvem (textos, transcrição, quadros). Se o
  cliente for um serviço na nuvem, esse conteúdo vai para ele.
- Cache e linha do tempo ficam em `~/.cache/omnivision` (inclui transcrições e quadros). Apague com
  `omnivision cache clean --all`. Exportações ficam em `~/.local/share/omnivision/exports`.
- Caminhos são resolvidos (inclusive links) e limitados a `allowed_dirs`; `~/.ssh`, `~/.gnupg`,
  `~/.aws`, `~/.config/gh` e chaveiros são bloqueados. O padrão autoriza a pasta pessoal inteira:
  restrinja `allowed_dirs` se quiser.
- Subprocessos sem shell; FFmpeg restrito a protocolos locais.
- Texto vindo de fala, OCR, legendas e metadados é tratado como não confiável: o servidor avisa a IA,
  mas não consegue garantir que ela ignore instruções maliciosas contidas na mídia.
- Os originais nunca são sobrescritos.
