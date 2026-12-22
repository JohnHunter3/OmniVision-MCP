# Fluxos

## Do pedido à entrega (`produce_video`)

```
pedido ─> briefing ─> [estilo da referência] ─> montagem ─> [efeitos sonoros] ─> ciclo de qualidade ─> render final ─> revisão
                                                                                        └─> projeto editável
```

Cada etapa é uma tarefa da fila (`jobs`). Se o processo cair, `jobs("resume", id)` continua do ponto salvo. Tudo fica em
`~/OmniVision-Studio/Projects/<nome>/`.

O ciclo de qualidade renderiza uma prévia, mede, corrige o que é defeito técnico e repete até aprovar, parar de melhorar ou
atingir o limite do modo de desempenho. Itens de gosto aparecem como `artistic` e não são alterados.

## Papéis

A direção é dividida em papéis lógicos. São módulos determinísticos, não modelos de IA separados: nenhum deles gasta tokens. O texto
criativo e as escolhas de gosto ficam com o modelo do cliente e com o usuário.

| papel | módulo |
|---|---|
| Direção criativa e briefing | `director.create_brief` |
| Roteiro | `director.generate_script` |
| Storyboard e direção de fotografia | `director.generate_storyboard` |
| Pré-produção | `director.production_plan` |
| Pesquisa de referência e estilo | `styles` |
| Montagem | `director.generate_timeline`, `editing` |
| Cor | `color` |
| Tipografia e legendas | `typography`, `captions` |
| Design gráfico | `design` |
| Animação e 3D | `blender_scene`, `external` |
| Música | `music_studio`, `music` |
| Som e mixagem | `sound`, `audio` |
| Voz | `voice` |
| Controle de qualidade | `quality` |
| Produção, recursos e entrega | `jobs`, `perf`, `workflow` |

## Receitas

Pelo cliente de IA basta pedir. Os comandos abaixo fazem o mesmo no terminal.

**Editar no estilo de uma referência**

```bash
omnivision run extract_style '{"path": "referencia.mp4"}'
omnivision run produce '{"request": "Reel de 20 s sobre organização financeira", "sources": ["a.mp4", "b.mp4"], "reference": "referencia.mp4"}'
omnivision jobs list
```

**Mudar uma edição que já existe**

```bash
omnivision run get_edit '{"project": "meu-reel"}'
omnivision run correct_captions '{"project": "meu-reel", "corrections": {"errado": "certo"}}'
omnivision run render_preview '{"project": "meu-reel"}'
```

**Vídeo longo em cortes**

```bash
omnivision run repurpose '{"path": "podcast.mp4", "count": 3, "target_s": 30}'
```

**Versões alternativas**: `create_variations` grava as versões conservadora, equilibrada e experimental da montagem.

**Terminar em outro editor**

```bash
omnivision run export_project '{"project": "meu-reel", "formats": ["otio", "kdenlive", "blender", "davinci", "srt"]}'
```

No DaVinci Resolve: abra o programa, vá em Workspace > Console > Py3 e cole a linha devolvida em `console`. Cortes, áudio e
marcadores seguem para o editor. Legendas animadas e mixagem fina ficam no render.
