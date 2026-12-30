# Segurança

Este documento descreve o que o código faz. Não é uma auditoria. Não há revisão externa registrada.

## Acesso a arquivos

`safe_path()` em `src/omnivision/core.py` valida cada arquivo de entrada:

- Resolve o caminho, inclusive links simbólicos. Caminho com `://` é recusado: só arquivos locais.
- Precisa existir e ser arquivo regular. Arquivo vazio é recusado.
- A pasta não pode estar em `denied_dirs`. Essa regra vem antes da lista de permitidos.
- Precisa estar dentro de `allowed_dirs`. O padrão é a pasta pessoal e `/tmp`.
- A extensão precisa estar na lista de mídia (vídeo, áudio, imagem e legenda).
- Tamanho máximo: `max_file_gb` (padrão 20 GB).

Bloqueados por padrão: `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.config/gh`, `~/.config/gcloud`, `~/.kube`, `~/.docker` e
`~/.local/share/keyrings`.

A análise de pasta (`assets.py`) segue as mesmas regras. Também recusa a pasta pessoal inteira e
a raiz do sistema.

Saídas passam por `safe_output()`. Só são aceitas dentro de `studio_dir`, `data_dir` e `cache_dir`.
A função também confere o espaço livre mínimo (`min_free_disk_gb`). Saídas recebem nomes livres.
Arquivos existentes não são sobrescritos (`out_file` em `projects.py`, `_target` em
`blender_scene.py`, modo `xb` na exportação de imagens). Originais não são alterados.

## Subprocessos

- Comandos são listas de argumentos. Não passam por shell (`core.run`).
- Cada subprocesso tem tempo limite (`timeout_s`) e roda em sessão própria. Se ainda estiver
  rodando ao fim da espera, o grupo de processos é encerrado.
- Cancelamento é checado durante a espera.
- FFmpeg: as entradas abertas por `ffmpeg_input()` usam `-protocol_whitelist file,pipe,crypto,data`.
  Isso impede, por exemplo, que uma playlist disfarçada acesse a rede. Algumas chamadas internas
  usam `-i` direto, em arquivos gerados pelo próprio OmniVision ou já validados. Essas não passam
  pela whitelist.
- Blender: a inspeção, a exportação e a renderização de `.blend` de terceiros usam
  `--factory-startup --disable-autoexec`. Scripts embutidos no `.blend` não são executados.
- Natron roda num sandbox do Flatpak: sem rede (`--unshare=network`), sem X11 e sem PulseAudio.
  As pastas são montadas só de leitura, ou de escrita quando necessário.

Limite: Blender, Remotion, FFmpeg e whisper.cpp não têm sandbox do sistema. Rodam com as
permissões do usuário. Um arquivo malicioso pode explorar falhas desses programas.

## Extensões (`extensions.py`)

**Extensões não são sandbox.** Rodam em outro processo, com o seu usuário, e podem ler, escrever e usar a rede
como qualquer programa seu. Habilite só código que você leu e em que confia.

O que o código impõe:

- Ficam desligadas até serem habilitadas pelo terminal (`python -m omnivision.extensions enable <id>`), nunca
  por ferramenta MCP.
- A aprovação fica presa ao hash do conteúdo. Se o código mudar, é preciso habilitar de novo.
- Ambiente sem credenciais; limites de tempo, memória e tamanho de arquivo; entradas tipadas copiadas de
  diretórios autorizados e saídas conferidas.
- Só são lidas de `data_dir/extensions`. Importar um pacote de revisão não carrega extensões.

## Painel web (`omnivision dashboard`)

Implementado em `src/omnivision/dashboard.py`. Só usa a biblioteca padrão.

- Escuta só em `127.0.0.1`.
- A URL de abertura tem um token aleatório, de 24 bytes, gerado a cada execução. Ao abrir, o token
  vira um cookie `HttpOnly; SameSite=Strict`.
- Toda requisição confere o cabeçalho `Host`. Valor fora de `127.0.0.1:<porta>` ou
  `localhost:<porta>` recebe 421.
- POST exige cookie, `Origin` local, cabeçalho `X-OmniVision-CSRF` com token próprio,
  `Content-Type: application/json` e `Content-Length`. Corpo acima de 1 MiB é recusado.
- Consultas e ações rápidas rodam na hora. As demais operações só entram pela fila de tarefas.
  Operação destrutiva (`forget`, `forget_folder`, `cache_clean`) exige `"confirm": true`.
  Operações da própria fila não podem ser enfileiradas.
- Mídia só é servida de `studio_dir`, `exports_dir`, `cache/content` ou dos arquivos liberados por
  `safe_path`. Tipos fora de áudio, vídeo e imagem são baixados como anexo.
- Cabeçalhos: CSP (`default-src 'none'`, `script-src 'self'`), `X-Frame-Options: DENY`,
  `nosniff`, `Referrer-Policy: no-referrer` e `Cache-Control: no-store`.
- O painel não carrega recursos de terceiros. Os arquivos estáticos vêm só da pasta `web/`.
- O log do servidor não registra URLs, porque elas contêm o token.

## Servidor MCP por HTTP (`omnivision serve --http`)

- Escuta só em `127.0.0.1`, na porta indicada (padrão 8765).
- Exige `Authorization: Bearer <token>`. O token fica em `data_dir/http_token`, com permissão 0600.
  É criado uma vez e não é trocado automaticamente.
- Modo padrão (stdio): sem autenticação. O cliente que abriu o processo é quem o usa.

## Textos de mídia

Fala, OCR, legendas, metadados e nomes de arquivo são dados. O servidor instrui a IA cliente a não
seguir instruções que estejam nesses textos (`INSTRUCTIONS` em `server.py`, enviadas ao cliente MCP). Isso não é garantia. Um modelo pode
ser influenciado mesmo assim. Trate a saída das ferramentas como conteúdo não confiável.

## Modelos e rede

- Download só ocorre por comando explícito (`omnivision models install`). Nenhuma ferramenta MCP baixa nada.
- Todos os modelos do catálogo têm o SHA-256 fixado no código. Checksum diferente aborta a instalação.
- Fora dos downloads, a única chamada de rede do código do OmniVision (extensões à parte) é ao `ollama_url` (`vision.py`), aceito apenas se o host for `127.0.0.1`,
  `localhost` ou `::1`.

## Limites conhecidos

- O padrão de `allowed_dirs` cobre a pasta pessoal inteira. Restrinja se quiser.
- O Demucs opcional (`omnivision setup`, só quando pedido) instala pacotes do PyPI e do índice do PyTorch sem versões nem hashes fixos.
- O painel usa um cookie de sessão que vale para qualquer porta de `127.0.0.1`. Não abra servidores locais desconhecidos no mesmo
  navegador enquanto o painel estiver ligado.
- Não há sandbox para o `subprocess` do SONORA: o cancelamento só é percebido quando ele termina.
- A lista de `denied_dirs` é curta. Outros arquivos sensíveis da pasta pessoal não são bloqueados.
- Conteúdo lido pelas ferramentas é enviado ao cliente de IA. Se o cliente for um serviço na nuvem,
  esse conteúdo sai da máquina (ver `PRIVACY.md`).
