# Privacidade

## Processamento local

- O código não envia mídia nem texto a serviços externos. Análise, transcrição, OCR, voz e render
  rodam na máquina.
- A única rede usada pelo código é:
  - o download de modelos, por comando explícito (`omnivision models install`);
  - a chamada ao `ollama_url`, só se `ollama_vision_model` estiver definido, e só para endereço local.
- O Natron roda sem rede (`--unshare=network`).
- Não há telemetria.
- Isso vale para o código do OmniVision, não para extensões. Uma extensão habilitada roda com o seu usuário
  e pode ler e gravar no disco e usar a rede. Os `effects` do manifesto são declaração do autor, não
  uma permissão imposta.
- Depois de instalar os pacotes e os modelos, o uso é offline. Sem o modelo `ocr-latin`, o OCR usa o que vem no
  pacote `rapidocr`, com qualidade menor em acentos, e registra um aviso no log.

Ponto de atenção: o modelo de IA do cliente (Claude, Codex, etc.) recebe o que as ferramentas
devolvem: textos, transcrições, quadros e metadados. Se esse cliente for um serviço na nuvem,
esse conteúdo sai da máquina pelo próprio cliente. O OmniVision não controla isso.

## O que é gravado e onde

Caminhos padrão. Veja `CONFIGURATION.md` para mudar.

| conteúdo | onde | observação |
|---|---|---|
| memória criativa (preferências, feedback; sem prazo de expiração), estilos, índice do acervo (caminhos, tags, vetores), fila de tarefas e histórico de execuções | `~/.local/share/omnivision/studio.db` | banco SQLite. Sobrevive a `cache clean` e ao `uninstall` |
| índice de hashes | `~/.cache/omnivision/index.db` | sem conteúdo de mídia |
| transcrições, quadros, análises | `~/.cache/omnivision/content/<hash>/` | cache. O mais antigo é apagado ao passar de `cache_limit_gb` (ao iniciar o servidor, ao fim da fila e com `cache clean`) |
| trechos de render | `~/.cache/omnivision/segments/` | `cache clean` mantém até 40% de `cache_limit_gb` |
| cache de compilação do librosa | `~/.cache/omnivision/numba/` | não é apagado por `cache clean` |
| modelos | `~/.local/share/omnivision/models/` | com SHA-256 registrado em `<nome>.sha256` |
| exportações sem projeto | `~/.local/share/omnivision/exports/` | ex.: `musica/`, `blender/` |
| projetos, versões, entregas, relatórios | `~/OmniVision-Studio/Projects/<nome>/` | a mídia de origem é referenciada, não copiada. Exceções: as exportações `pacote` (cópia em `media/`) e `davinci` (mídia convertida). Confira antes de compartilhar a pasta |
| backups do banco e da configuração | `~/.local/share/omnivision/backups/<data>/` | `studio.db` e `config.toml` (`omnivision backup`) |
| cópias das configurações dos clientes | `backups/<data>/` com `manifest.json` | feitas antes de cada alteração nos clientes |
| diagnóstico de integrações | `~/.local/share/omnivision/diagnostics.json` | resultado de `capabilities --test` |
| log | `~/.local/share/omnivision/omnivision.log` | até 3 arquivos de 1 MB |
| log da fila | `~/.local/share/omnivision/worker.log` | trocado ao passar de 5 MB |
| token do modo HTTP | `~/.local/share/omnivision/http_token` | só com `serve --http`; permissão 0600 |

As pastas base de cache e de dados são criadas com permissão 0700. As pastas de projeto usam
a permissão padrão do sistema, exceto a própria pasta do projeto (0700).

## Pacotes para compartilhar

`export_package` troca os caminhos das fontes por referências e corta caminhos locais encontrados nos textos.
O `.zip` ainda leva os nomes dos arquivos de origem, o nome do projeto, o briefing, as notas de versão, os
comentários, as decisões e os nomes declarados dos participantes. A mídia só entra com `include_media`, e a
prévia só com `include_preview`. `export_review` leva o nome do revisor, comentários e decisões.
Abra e confira o pacote antes de enviar. O OmniVision não o envia.

## Como apagar

- Esquecer uma preferência:
  `omnivision run forget '{"key": "<chave>"}'`. Também aceita `memory_id`, `project` e `domain`.
  O histórico da preferência é apagado junto.
- Limpar o cache: `omnivision cache clean` (até `cache_limit_gb`) ou `omnivision cache clean --all`.
  Para o cache do Numba: apagar `~/.cache/omnivision/numba/` à mão.
- Tirar uma pasta do acervo: `omnivision run forget_folder '{"folder": "<pasta>"}'`.
  Os arquivos não são tocados. Só saem do índice.
- Apagar um estilo: `omnivision run delete_style '{"name": "<nome>"}'`.
- Projetos: não há comando de exclusão. `archive_project` move para `Archive/`. Para apagar de vez,
  remova a pasta `~/OmniVision-Studio/Projects/<nome>/` à mão.
- Backups: não há comando. Remova a pasta `~/.local/share/omnivision/backups/<data>/` à mão.
- Tudo de uma vez: `scripts/uninstall.sh --purge`. Apaga cache, modelos, exportações, log e token.
  Mantém `studio.db`, `backups/`, o repositório e a pasta do estúdio. Veja `INSTALLATION.md`.

Para apagar memória e projetos, a remoção é manual. Não há comando que apague `studio.db` ou a
pasta `OmniVision-Studio` de uma vez.

## Originais

- Arquivos de entrada não são sobrescritos. Saídas são sempre novas.
- `safe_output` só grava dentro de `studio_dir`, `data_dir` e `cache_dir`.
  Veja `SECURITY.md`.
