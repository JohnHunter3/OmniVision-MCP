# Ferramentas MCP

São 15 ferramentas. As 11 primeiras existem desde a 0.1.0 e continuam com os mesmos nomes. O restante das funções passa por
`run_operation`, para não ocupar o contexto do modelo com centenas de esquemas.

| ferramenta | o que faz |
|---|---|
| `analyze_video` | análise sincronizada; modos `auto`, `quick`, `standard`, `deep`, `forensic`; trecho por `start_time` e `end_time` |
| `get_metadata` | metadados e integridade |
| `extract_frames` | imagens ou mosaico |
| `get_timeline` | eventos paginados e filtráveis |
| `search_video` | busca em fala, texto na tela e eventos, sem diferenciar acentos |
| `inspect_moment` | o que acontece num instante, com quadros |
| `transcribe` | transcrição; exporta srt, vtt, txt, json |
| `analyze_audio` | técnico, sons, música, mix, master; espectrograma |
| `compare_videos` | 2 a 10 arquivos |
| `list_operations` | operações por grupo ou por busca |
| `run_operation` | executa qualquer operação; `background=true` manda para a fila |
| `produce_video` | pedido completo: briefing, montagem, revisão, render final e projeto editável |
| `creative_memory` | preferências, feedback e perfil criativo |
| `jobs` | acompanhar, cancelar e retomar tarefas |
| `get_capabilities` | o que funciona nesta máquina, por área |

## Exemplos de pedidos

- "Analise esse vídeo."
- "Em que momento aparece o valor da parcela?"
- "Faça um Reel de 20 segundos com estes três arquivos, no estilo deste vídeo de referência."
- "Corte este podcast em três vídeos curtos com legenda."
- "Crie um carrossel de cinco páginas sobre reserva de emergência."
- "As legendas ficaram poluídas. Nunca mais use glitch."

## Exemplo de resposta (`analyze_video`, resumida)

```json
{"analysis_id":"ov_1a2b3c4d5e6f","mode":"standard","media":{"duration_s":9.0,"resolution":"1080x1920"},
 "visual":{"scenes":3,"cuts":2,"cut_times_s":[3.0,6.0]},
 "speech":{"language":"pt","text":"Olá! Hoje a promoção é especial..."},
 "on_screen_text":["00:00.000-00:02.000 OFERTA R$ 499,90"],
 "audio":{"speech_present":true,"music_present":false}}
```

## Operações

Pelo terminal: `omnivision ops [grupo]` e `omnivision run <operação> '<JSON>'`. `?` marca parâmetro opcional.

<!-- operações: gerado por scripts/gen_tools_doc.py -->

244 operações em 30 grupos.

### generate

- `list_generators(modality?)`: Motores generativos opcionais: modalidade, requisitos, licença, configurado, disponível e já testado aqui.
- `select_generator(modality?, language?, provider?)`: Escolhe o motor para uma modalidade, com a razão e as alternativas. O simulador só entra se pedido pelo nome.
- `generate_asset(text, modality?, voice?, language?, speed?, provider?, output?, timeout_s?)`: Gera um artefato com um motor local, em processo isolado; só entrega se a saída passar na validação.

### campaign

- `define_campaign(name, data, pieces, brand?, sources?, profiles?, use?)`: Cria a campanha. Textos usam {dado}. use: uso que as fontes precisam ter declarado para entrar na entrega.
- `update_campaign(campaign, data?, brand?, pieces?, dry_run?)`: Altera dados, marca ou peças (por id) e diz quais peças são afetadas. dry_run só mostra.
- `plan_campaign(campaign)`: Simulação sem efeitos: o que seria construído ou reaproveitado, o custo e o que está bloqueado.
- `build_campaign(campaign, pieces?, quality?)`: Constrói só o que falta ou mudou. Cancelado (cancel_job), pode ser chamado de novo sem duplicar.
- `campaign_status(campaign)`: Situação de cada peça: dados e fontes de que depende, bloqueios, validação técnica e aprovação (separadas).
- `approve_piece(campaign, piece, by, note?, simulated?)`: Registra o julgamento de uma pessoa sobre a versão atual. Validação técnica não aprova nada.
- `confirm_fact(campaign, piece, key, by, note?, scene?)`: Uma pessoa confirma um dado que a conferência automática não resolveu (key de facts em campaign_status).
- `export_campaign(campaign, approved_only?)`: Pacote de entrega com índice, manifesto, limitações e instruções; sem originais nem caminhos pessoais.
- `verify_campaign_package(path)`: Reabre um pacote em qualquer pasta: confere arquivos e hashes do manifesto e decodifica os vídeos.

### localize

- `define_localization(name, segments?, video?, subtitles?, campaign_name?, piece?, glossary?, protected?, pronunciation?)`: Cria a localização (origem pt) de segments [{id,start,end,text,speaker,kind}], de subtitles ou de uma peça de campanha.
- `set_translations(localization, language, translations, origin?)`: Grava traduções fornecidas, por id de segmento, em um idioma (en|es). Os outros idiomas não mudam.
- `update_source(localization, segments)`: Corrige o texto de origem e aponta as traduções que ficaram desatualizadas. O histórico é mantido.
- `approve_translations(localization, language, by, ids, reason)`: Registra revisão humana de avisos de redação (negação, condição, glossário). Valor divergente não se aprova.
- `localization_status(localization)`: Pendências, desatualizações, divergências e versões construídas de cada idioma.
- `build_localization(localization, languages?, voices?, dub?, bed?, quality?)`: Legendas SRT/VTT, locução, vídeo e projeto por idioma. voices: {locutor: F1–F5|M1–M5}. Só refaz o que mudou.

### copilot

- `reference_profile(path, authorized?, name?)`: Características mensuráveis de uma referência autorizada (ritmo, cortes, proporções, paleta, volume), com unidade, origem e confiança. Não guarda caminho, texto, trecho nem música. authorized: você tem permissão.
- `propose_openings(project, style, length?, calmer?, dimensions?)`: Duas aberturas originais: A segue o perfil; B varia só o ritmo (planos `calmer` vezes mais longos). Usa apenas material do projeto. Cor, legenda, títulos e áudio do projeto ficam como estão.
- `preview_command(project, text, position?, selection?)`: Interpreta um comando em português e devolve a prévia (ou uma pergunta). Não grava a timeline. position: instante do player no momento do pedido; selection: id da cena ou nome de marcador.
- `apply_preview(project, preview_id)`: Grava a prévia como nova versão. Repetir devolve a mesma versão; prévia de versão antiga é recusada.
- `cancel_preview(project, preview_id)`: Descarta uma prévia ainda não aplicada.

### restore

- `inspect_audio_damage(path, start?, end?)`: Mede clipping, ruído de fundo e nível de um trecho, comparado ao restante do arquivo. Não altera nada.
- `restore_audio(path, start?, end?, steps?, project?)`: Restaura um trecho (declip leve, redução de ruído, nível) em arquivo novo, com medida antes e depois.

### video

- `analyze_image(path, request?)`
- `detect_scenes(path, threshold?, start?, end?)`
- `detect_transitions(path)`
- `analyze_motion(path, start?, end?)`
- `analyze_camera_motion(path, start?, end?)`: Estima pan/tilt/zoom/rotação pela transformação afim entre quadros.
- `compare_frames(path_a, time_a, path_b, time_b)`
- `identify_repeated_elements(path)`

### vision

- `detect_objects(path, max_frames?, start?, end?, confidence?)`
- `track_objects(path, start?, end?, interval?, max_frames?)`
- `describe_scene(path, time_s, question?)`: Descrição por modelo de visão local (Ollama), quando houver um instalado.
- `analyze_composition(path, max_frames?, start?, end?)`
- `analyze_colors(path, max_frames?, start?, end?)`
- `analyze_lighting(path, max_frames?, start?, end?)`
- `analyze_visual_quality(path, max_frames?, start?, end?)`

### text

- `extract_text(path, time_s?)`
- `extract_text_timeline(path, interval?, max_frames?, start?, end?)`
- `detect_subtitles(path)`: Legendas queimadas: textos centralizados, na metade inferior, que mudam ao longo do tempo.

### audio

- `extract_audio(path, fmt?, start?, end?)`
- `analyze_audio(path, start?, end?, silence_db?, min_silence?)`
- `analyze_loudness(path)`: EBU R128 (LUFS, LRA, true peak) medido pelo ffmpeg.
- `detect_speech(path)`
- `classify_audio(path, window?)`: Rótulos AudioSet por janela (voz, música, instrumentos, efeitos, ambiente).
- `voice_music_balance(path)`: Compara o nível nos trechos com voz e sem voz (indício do equilíbrio voz/trilha).
- `render_audio_image(path, kind?)`
- `measure_av_sync(path, max_offset?)`: Atraso entre imagem e som em mídia com marcadores (claquete, palma ou par clarão+bipe).
- `report_markdown(path)`
- `separate_audio_sources(path, stems?)`: Separação de fontes com Demucs (ambiente opcional instalado à parte).

### external

- `list_remotion_templates()`
- `render_remotion(template, props, duration?, size?, fps?, project?, transparent?, still?, fmt?)`: Renderiza um modelo próprio. `still` (segundos) gera um PNG desse instante.
- `compose_natron(background, foreground?, operations?, project?, start?, duration?, fmt?)`: Compõe com nós reais do Natron (Read → ajustes → Merge → Write) e salva um .ntp editável.
- `inspect_natron(path)`: Lista os nós de um .ntp lendo apenas o XML: nenhum script, expressão ou callback é executado.

### voice

- `list_voices()`: Vozes locais disponíveis, com altura medida, e o que não está instalado.
- `narrate(text, voice?, language?, speed?, pause?, project?, steps?, enhance?, style?, pronunciation?)`: Narração local em WAV com os tempos de cada frase e palavra (prontos para legenda). voice: F1–F5, M1–M5.
- `clean_voice(path, strength?, target_lufs?, project?)`: Limpa a fala: ruído, graves, sibilância, equilíbrio e volume, na medida do que o áudio precisa.
- `edit_audio(path, keep?, gain_db?, speed?, pitch?, fade_in?, fade_out?, fmt?, reverse?)`: Edição simples: trechos a manter ([[ini, fim], ...]), ganho, velocidade, tom em semitons, fades e formato.
- `mix_audio(tracks, duration?, target_lufs?, true_peak_db?, duck_db?, project?, name?)`: Mixa faixas [{src, role: voice|music|sfx, at, gain_db, pan, fade_in, fade_out, automation, duck}] com ducking automático.
- `master_audio(path, target_lufs?, true_peak_db?, project?, reference?)`: Masterização medida: corrige só faixas fora do normal (ou do que a referência tem), cola e limita.

### speech

- `transcribe(path, language?, start?, end?, force?)`
- `detect_language(path)`
- `generate_subtitles(path, fmt?, language?, max_chars?)`
- `align_transcript(path, text, language?)`: Alinha um roteiro fornecido aos timestamps por palavra da transcrição.
- `detect_speakers(path, num_speakers?)`
- `extract_dialogue(path, language?)`

### music

- `analyze_music(path)`
- `detect_instruments(path)`
- `analyze_music_detail(path, start?, duration?)`: Andamento variável, melodia principal, transientes e dinâmica por trecho. Complementa analyze_music.
- `melody_to_midi(path, start?, duration?)`: Transcreve a melodia principal para MIDI aproximado, com o mapa de andamento quando ele varia.
- `analyze_mix(path)`
- `analyze_mastering(path)`
- `export_reaper(path)`: Marcadores CSV, ReaScript (tempo + regiões) e MIDI estimado dos acordes.
- `list_genres()`: Gêneros com receita completa de composição e os que só têm perfil de estilo.
- `genre_profile(genre)`: BPM, groove, harmonia, timbres, forma e o que evitar num gênero, com a confiança da fonte.
- `search_instruments(query, genre?, role?, limit?)`: Timbres instalados para um papel, ordenados pelo som medido, pelo gênero, pelas preferências e pela repetição recente.
- `plugin_catalog(query?, category?, format?, limit?, offset?)`: Catálogo de instrumentos: fabricante, formato, categoria, preset, caminho e se o som já foi conferido.
- `generate_midi(genre, bpm?, key?, mode?, bars?, progression?, seed?, humanize?, project?, name?)`: Composição original em MIDI (uma faixa por papel), sem abrir o REAPER.
- `preview_midi(midi, stems?, sample_rate?, project?, name?)`: Prévia TÉCNICA (não é produção): MIDI -> WAV mono com síntese simples, sem estúdio. stems=True grava uma faixa por pista, alinhadas.
- `music_version(brief?, parent?, edits?, project?, name?)`: Versão comparável de uma música original: MIDI, prévia sintética, faixas, plan.json e verificações técnicas.
- `music_listening_sheet(version_a, version_b, project?)`: Pacote A/B para um ouvinte humano: duas prévias no mesmo volume (LUFS), ficha em branco, gabarito separado.
- `create_music_project(genre, title?, bpm?, key?, mode?, bars?, progression?, seed?, instruments?, queries?, tracks?, mix?, master?, target_lufs?, register?, project?)`: Música original como projeto REAPER editável, mixada e masterizada.
- `mix_music(rpp, roles, genre?, project?, vocal?)`: Equilibra um projeto REAPER pelo volume medido de cada faixa e pelo papel dela; grava outro .rpp.
- `master_music(rpp, genre, target_lufs?, true_peak_db?, project?, formats?)`: Master dentro do próprio projeto REAPER, com volume conforme o gênero e o pico real conferido após o render.
- `critique_music(path, genre, rpp?, roles?, vocal?, deep?)`: Crítica técnica com evidências e o que continua dependendo de ouvido humano.
- `inspect_reaper(rpp)`: Faixas, efeitos, envios, automações e regiões de um projeto REAPER, lidos pelo próprio REAPER.
- `render_reaper(rpp, stems?, fmt?, project?)`: Renderiza um projeto REAPER inteiro ou faixa por faixa (stems).
- `export_music_midi(rpp, project?)`: Exporta as notas de um projeto REAPER para .mid, uma faixa por track.

### social

- `analyze_reel(path)`
- `analyze_hook(path, seconds?)`
- `analyze_pacing(path)`
- `analyze_cta(path)`
- `suggest_clips(path, target_s?, count?)`
- `suggest_thumbnail(path, count?)`
- `analyze_caption_readability(path)`
- `analyze_social_format(path)`
- `compare_videos(paths)`: Compara vídeos, áudios e imagens (duplicatas, trechos comuns, qualidade e assunto).

### semantic

- `semantic_search(path, query, count?, interval?)`: Acha momentos por significado ("pessoa sorrindo", "red car at night"). Inglês é mais preciso.
- `describe_content(path, max_scenes?)`: Ambiente, ação, produto e enquadramento prováveis por cena, e semelhança entre as cenas.
- `analyze_people(path, max_frames?, start?, end?)`: Rostos, direção da cabeça, expressão aparente, pose e gestos. Não identifica pessoas.
- `segment_subject(path, time_s?, max_width?)`: Recorta o assunto principal de um quadro: PNG transparente e caixa do assunto.
- `detect_changes(path, time_a, time_b, path_b?)`: Regiões que mudaram entre dois quadros (compensa pequenos movimentos de câmera).
- `spatial_relations(path, time_s?)`: Posição e relações entre objetos detectados num quadro.

### style

- `analyze_reference(path, aspects?)`: Edição, cor, tipografia, som e música de um vídeo de referência, num relatório compacto.
- `analyze_editing_style(path)`: Versão compacta para o cliente: sem a lista completa de planos.
- `analyze_typography(path, max_items?)`: Hierarquia, cores, contraste, peso, posição, animação e ritmo de leitura dos textos na tela.
- `analyze_sound_design(path)`: Efeitos detectados, relação com os cortes do vídeo, ambiência e volume geral.
- `analyze_color_grade(path, max_frames?)`: Luminância, contraste, saturação, temperatura, zonas tonais, clipping e consistência entre planos.
- `extract_style(path, name?)`: Transforma a análise da referência num estilo aplicável. name: também salva com esse nome.
- `save_style(name, style)`: Guarda um estilo; se já existir, cria nova versão e mantém a anterior no histórico.
- `get_style(name)`
- `list_styles()`
- `compare_styles(a, b)`: Diferenças entre dois estilos e uma semelhança de 0 a 1 por aspecto.
- `merge_styles(a, b, weight?, take?, name?)`: Mistura dois estilos. weight: peso de b (0..1). take: {"color": "a", "captions": "b"} força a origem.
- `delete_style(name)`
- `apply_style(timeline, style, aspects?, project?, domain?, match_reference_color?)`: Aplica um estilo a uma timeline existente. Preferências "evitar" do usuário vencem o estilo. match_reference_color: cria uma LUT por clipe principal a partir da referência (se o arquivo existir).
- `generate_edit_plan(style, brief?)`: Instruções de edição legíveis para humanos e IA, a partir de um estilo.

### edit

- `export_edit(path, fmt, segments?)`: Gera arquivos derivados. `segments` ([[início, fim], ...]) substitui os cortes detectados.
- `providers()`: Capacidades declaradas. Nada é enviado para a nuvem: não há cliente externo implementado.
- `generate_timeline(sources, brief?, style?, music?, project?, domain?, options?)`: Primeira montagem completa: melhores trechos, cortes, enquadramento, zoom, transições, legendas, música e cor, conforme briefing, estilo e preferências. options (pedido atual, vence a preferência): pacing, zoom, transitions, captions (false desliga; objeto troca style, density, size...), max_pause, seed, approach (demonstração|explicação). Com required/forbidden/preserve no briefing, o corte é por frase inteira.
- `remove_silence(path, max_pause?, captions?, language?)`: Timeline sem pausas, hesitações e repetições. A mídia original não muda.
- `auto_reframe(timeline, format?)`: Muda o formato da timeline e ajusta o corte de cada clipe a rostos, assunto e texto; usa margens quando o corte esconderia algum deles.
- `synchronize_music(timeline, music, tolerance?, every?, gain_db?)`: Coloca a música e move os cortes para a batida mais próxima (só apara ou estende dentro da mídia). every: 1 = toda batida, 2 = a cada duas, 4 = compasso.
- `match_color(path, reference, strength?)`: Cria uma LUT .cube que aproxima as cores de `path` às da referência. Use em look.lut.
- `auto_correct_color(path, strength?)`: LUT de correção básica: equilíbrio de branco, pontos de preto/branco e exposição, sem estourar.
- `generate_captions(path, fmt?, style?, language?, corrections?)`: Legenda dinâmica de um vídeo/áudio ou de uma legenda existente. style: clean|karaoke|highlight|pop|box.
- `list_fonts(filter_text?)`
- `make_sfx(kind, duration?, seed?, intensity?)`: Gera um efeito original em WAV (whoosh, riser, impact, bass_drop, glitch, click, pop, ...).
- `plan_sound_design(timeline, density?, seed?)`: Coloca efeitos onde a edição pede (transições, títulos, zoom) e devolve a timeline com eles. density: low|medium|high. Não cobre fala: efeitos ficam mais baixos sob a voz.
- `export_master(path, fmt?)`: Converte uma entrega para outro formato: prores, h265, vp9, av1, gif, wav, mp3, flac.
- `convert_dynamic_range(path, to?)`: Converte HDR→SDR com mapeamento de tons, ou SDR→HDR (hdr10 ou hlg) sem inventar brilho que não foi gravado.
- `find_highlights(path, markers?, terms?, before?, after?, max_clip?, max_clips?, order?, reject?, restore?, project?, chapters?, repeated?, max_transcribe?)`: Acha highlights numa gravação e monta uma timeline revisável (marcadores, visual, som, termos).

### blender

- `create_blender_scene(spec, project?, name?, preview?)`: Monta a cena, salva um .blend editável (arquivos embutidos, simulações assadas) e uma prévia PNG.
- `render_blender(blend, project?, start?, end?, engine?, samples?, scale?, fmt?, still?)`: Renderiza um .blend: vídeo (mp4, webm_alpha, mov_alpha), sequência png/exr ou um quadro (`still`).
- `create_motion_graphics(kind, text?, subtitle?, items?, colors?, duration?, size?, project?, render?, transparent?)`: Atalho: monta a cena de um motion graphic pronto e, se pedido, renderiza (mp4 ou webm com alfa).
- `motion_sequence(scenes, data?, colors?, size?, position?, fmt?, project?, name?, engine?, samples?)`: Vinheta de várias cenas (kinds de create_motion_graphics) com texto, duração, cor e posição editáveis.
- `vignette_over(video, text, subtitle?, colors?, camera?, start?, duration?, position?, data?, project?, name?, engine?, samples?, export_glb?)`: Vinheta 3D (título extrudado) com alfa e câmera controlada, composta sobre um vídeo, sem alterar o original.
- `inspect_blend(path)`: Cenas, objetos, materiais, animação e arquivos ausentes; scripts embutidos não são executados.
- `export_scene(blend, fmt?, project?)`: Exporta para glb/gltf/obj/fbx e confere reabrindo o resultado em um Blender limpo.

### design

- `create_design(kind, title?, subtitle?, body?, cta?, image?, logo?, palette?, font?, layout?, size?, project?, name?, domain?, scheme?)`: Cria a peça em SVG editável, renderiza o PNG e devolve a validação medida.
- `create_thumbnail(title, image?)`: Atalho para miniatura de 1280×720.
- `create_carousel(slides)`: Atalho: cada item de `slides` (texto ou {title, text}) vira um slide numerado.
- `design_variations(params, count?)`: Variações que mudam layout e esquema de cores.
- `validate_design(path_svg)`: Mede no render e na geometria: margens, sobreposição, contraste, tamanho, grade e fontes.
- `edit_design(path_svg, changes)`: Altera texto, cor, fonte, tamanho ou posição por id; grava um arquivo novo e revalida.
- `storyboard_sheet(storyboard, project?)`: Folha de storyboard: um quadro por plano, com enquadramento, duração e texto.
- `export_design(path_svg, fmt?, scale?, transparent?)`: Exporta para png, pdf, jpg, webp, ora (camadas) ou kra (via Krita).

### project

- `create_project(name, domain?, sources?, brief?)`: Cria a pasta do projeto. As mídias são referenciadas pelo caminho, nunca copiadas.
- `list_projects(archived?)`
- `get_project(project)`: Situação do projeto: fontes ausentes ou alteradas, versões, entregas e últimos eventos.
- `add_sources(project, sources)`
- `start_edit(project, brief?, style?, music?, options?)`: Primeira montagem do projeto a partir das fontes registradas (salva a versão 1 em diante).
- `get_edit(project, version?)`: Timeline do projeto em formato compacto, com o tempo de cada clipe.
- `save_timeline(project, tl, note?, base_version?)`
- `load_timeline(project, version?)`
- `edit_project(project, operation, params?)`: Aplica uma edição à timeline atual do projeto e salva como nova versão. operation: apply_style, auto_reframe, synchronize_music, plan_sound_design, apply_corrections ou set (params = campos da timeline a trocar, ex.: {"look": {"preset": "cinema"}}).
- `correct_captions(project, corrections)`: Troca palavras das legendas do projeto ({"errado": "certo"}) sem mudar o tempo.
- `render_preview(project, version?, mode?)`: Prévia reduzida em previews/. Trechos inalterados vêm do cache.
- `render_final(project, version?, mode?)`: Entrega em resolução total em exports/ (nunca sobrescreve uma anterior).
- `export_project(project, formats, version?)`: Projeto editável em editable/: otio, edl, mlt, kdenlive, blender, davinci (pasta com mídia convertida e script); pacote (Kdenlive com a mídia junto e caminhos relativos); legendas: srt, vtt, ass, json, svg.
- `review_project(project, path?, version?)`: Revisão técnica da última entrega do projeto contra a timeline; salva o relatório.
- `create_variations(project, names?, custom?, music?)`: Gera versões alternativas da montagem do projeto (cada uma vira uma versão salva da timeline).
- `restore_version(project, version)`: Volta a uma versão anterior criando uma nova; nada é apagado.
- `duplicate_project(project, new_name)`
- `archive_project(project, restore?)`: Move para Archive (ou de volta). Não apaga nada.
- `produce(request, sources, name?, domain?, music?, reference?, style?, brief?, formats?, sfx?, wait?)`: Fluxo completo em segundo plano: briefing → montagem → efeitos → ciclo de qualidade → render final → revisão → projeto editável. Devolve workflow_id; acompanhe com get_job. sfx: low|medium|high.

### director

- `create_brief(request, project?, domain?)`: Interpreta um pedido em linguagem natural e completa com as preferências. Campos podem ser informados diretamente (format, duration_s, goal, audience, tone, cta, points, music, palette, required, forbidden, preserve, materials). Padrões voltam em `assumptions` (trocáveis) e o que não se presume em `pending`.
- `generate_script(brief, points?)`: Roteiro por blocos com tempo, objetivo e limite de palavras. Usa os `points`; o que falta fica marcado.
- `generate_storyboard(script, style?)`: Quadros com enquadramento, movimento e texto por bloco, alternando para não repetir.
- `production_plan(brief, script?, storyboard?)`: Pré-produção: equipe mínima, câmera, luz, arte, música, edição, recursos, cronograma e checklist.
- `repurpose(path, count?, target_s?, format?, style?, domain?, language?, name?)`: Vídeo longo → cortes curtos, cada um num projeto editável próprio com legenda, título e enquadramento.
- `propose_cuts(sources, brief, language?)`: Duas propostas com a mesma mídia (guiada por demonstração e por explicação), com intervalos e motivos. Nada é renderizado nem salvo; aplique uma passando proposta.apply em options de start_edit.

### quality

- `validate_media(path, expected?)`: Validação rápida do arquivo: abre, decodifica inteiro, resolução, fps, duração e trilhas. expected: {width, height, fps, duration_s, audio: true}.
- `review_render(path, timeline?, checks?)`: Revisão técnica de uma entrega. Com a timeline, também confere duração, sincronia e falas cortadas. checks: file, video, audio, text, speech (padrão: todos).
- `suggest_corrections(review)`: Ações para os defeitos técnicos; `automatic` indica o que apply_corrections sabe fazer.
- `apply_corrections(timeline, corrections)`: Aplica na timeline (não no vídeo) as correções automáticas. Devolve o que mudou.
- `run_quality_cycle(project, quality?, iterations?, checks?)`: Renderiza, revisa e corrige até aprovar, parar de melhorar ou atingir o limite. Fica com a melhor versão.
- `compare_versions(a, b)`: Compara duas entregas. VMAF/SSIM/PSNR e trechos diferentes (com tempo e quadros) só quando o conteúdo é o mesmo (duração e proporção iguais).
- `fidelity(reference, distorted)`: VMAF, SSIM e PSNR de uma cópia contra a referência (mesma edição).

### memory

- `remember(kind, key, value, project?, domain?, source?, evidence?, confidence?, reason?)`: Grava ou atualiza um registro (a versão anterior fica no histórico).
- `recall(query?, kind?, project?, domain?, limit?)`: Busca na memória por termos (sem acento), tipo e escopo.
- `forget(memory_id?, key?, project?, domain?)`: Exclui de vez um registro (por id) ou uma preferência (por chave e escopo), com o histórico.
- `learn_preference(key, value, project?, domain?, evidence?, explicit?)`: Aprende uma preferência. Evidências repetidas elevam a confiança; as contrárias a reduzem.
- `register_feedback(text, project?, domain?, target?, rating?, preferences?)`: Registra feedback e aprende preferências. Pontual fica no projeto; termos como 'sempre' ou 'nos próximos', ou a repetição em outro projeto, ampliam para o domínio/global.
- `judge_result(target, approved, reason?, project?, domain?)`: Aprova ou rejeita um resultado (versão, estilo, render).
- `get_creative_profile(project?, domain?, min_confidence?)`: Preferências efetivas: global < domínio < projeto. Domínios nunca se misturam.
- `explain_preference(key, project?, domain?)`: De onde veio a preferência: valor efetivo, evidência e histórico de mudanças.
- `export_profile(project?, domain?)`
- `import_profile(path)`
- `reset_profile(confirm?, project?, domain?)`: Apaga preferências do escopo (ou todas). Faz backup do banco antes.
- `suggest_from_versions(project, approved, proposed?)`: Compara a versão proposta com a que a pessoa aprovou (número explícito) e sugere preferências. Não grava nada: confirme cada uma executando o `apply` dela; desfaça com undo_preference.
- `undo_preference(key, project?, domain?)`: Desfaz a última mudança de uma preferência no escopo: volta ao valor anterior ou, se não havia, remove.

### metrics

- `import_metrics(path, dataset, definitions?, campaign?, revise?)`: Importa CSV/JSON de métricas. Repetir o mesmo arquivo não soma nada; mudar um registro exige revise=True.
- `plan_test(dataset, test, metric, variable, variants, min_sample?, horizon_days?, min_difference?)`: Fixa, antes dos dados, métrica principal, variável alterada, amostra mínima, horizonte e regra de decisão.
- `compare_metrics(dataset, test)`: Aplica os critérios fixados: taxas com numerador, denominador e IC 95%; inconclusivo se faltar base.
- `confirm_suggestion(dataset, test, suggestion_id, confirm?, project?, domain?)`: Só com confirmação explícita a sugestão vira preferência, e só num projeto ou domínio (nunca global).

### library

- `index_folder(folder, tags?, max_files?)`: Indexa uma pasta (com subpastas). Arquivos inalterados são pulados; os apagados saem do índice.
- `search_assets(query?, kind?, limit?)`: Busca por nome, etiqueta, texto e significado visual ("vídeo com iluminação azul").
- `tag_asset(path, tags)`
- `find_duplicates()`: Arquivos idênticos (mesmo conteúdo) no acervo. Só informa; nada é apagado.
- `forget_folder(folder)`: Tira uma pasta do índice (os arquivos continuam no lugar).
- `library_status()`
- `index_content(folder?, extract?, max_files?, language?)`: Atualiza o índice de trechos. extract=["fala","texto","objeto"] roda essas análises locais (demorado).
- `search_content(query, kind?, modalities?, folder?, use?, page?, page_size?)`: Busca o momento dentro dos arquivos (fala, texto na tela, objetos, tags), com evidência e paginação.
- `declare_rights(path, uses, license?, note?, expires?)`: Declara os usos permitidos de um arquivo ou pasta (lista vazia = nenhum). É declaração sua, não verificada.

### jobs

- `submit_job(operation, params?, priority?, after?, start?)`: Põe uma operação na fila (prioridade 1 = primeiro). after: ids que precisam terminar antes.
- `submit_workflow(steps, name?, start?)`: Fluxo com dependências. Cada etapa: {id, operation, params, after}. Um parâmetro "$etapa.campo" recebe o resultado de outra etapa (a dependência é criada sozinha).
- `get_job(job_id)`: Situação e resultado de uma tarefa (job_...) ou de um fluxo inteiro (wf_...).
- `list_jobs(status?, limit?)`
- `cancel_job(job_id)`: Cancela uma tarefa ou um fluxo. O que está em execução para em até um segundo.
- `resume_job(job_id)`: Recoloca na fila o que falhou, foi cancelado ou interrompido. Etapas prontas não são refeitas.
- `wait_job(job_id, timeout?)`: Espera terminar (até `timeout` segundos) e devolve a situação.
- `purge_jobs(days?)`: Remove do histórico as tarefas encerradas há mais de `days` dias (não apaga entregas).

### learning

- `recommend_strategy(operation)`: Compara estratégias já usadas numa operação: sucesso, nota, tempo e memória.
- `experiment(operation, strategies, base_params?, metric?, higher_is_better?)`: Roda a mesma operação com 2-4 conjuntos de parâmetros sobre o mesmo material e compara. metric: caminho no resultado (ex.: 'score' ou 'loudness.integrated_lufs'); vazio = tempo.
- `regressions(factor?, minimum?)`: Operações cujas 3 execuções mais recentes ficaram bem mais lentas ou passaram a falhar.
- `run_history(operation?, limit?)`

### extension

- `list_extensions()`: Extensões instaladas, se estão habilitadas e suas operações. Habilitar só pelo terminal.
- `run_extension(extension, operation, params?)`: Executa uma operação de extensão habilitada (processo separado, sem sandbox).

### review

- `export_package(project, include_media?, include_preview?)`: Pacote portátil (.zip) para outro perfil. Mídia e prévia só entram se pedidas.
- `import_package(path, name?)`: Abre um pacote como projeto novo. Nada existente é sobrescrito; extensões nunca são carregadas.
- `relink_media(project, files)`: Religa as referências `media://` a arquivos locais com o mesmo conteúdo.
- `set_reviewer_role(project, person, role, by?)`: Define o papel de um perfil (simulação local). O primeiro perfil precisa ser o owner.
- `add_comment(project, author, text, time_s, end_s?, version?)`: Comentário preso à versão, ao instante e ao trecho da fonte.
- `resolve_comment(project, comment, by, reopen?)`
- `decide_review(project, by, decision, expected_version, note?)`: Aprova, rejeita ou reabre a versão que o revisor realmente viu.
- `list_review(project)`: Comentários recolocados na versão atual (deslocados ou órfãos) e situação da aprovação.
- `export_review(project, author)`: No perfil que recebeu o pacote: devolve comentários, decisões e, se houver, a timeline proposta.
- `import_review(project, path)`: No projeto de origem: junta comentários (nunca apaga) e recusa decisão ou edição feita sobre versão antiga.

### system

- `cache_status()`
- `cache_clean(everything?, limit_gb?)`: LRU: remove os conteúdos usados há mais tempo até caber no limite.
- `models_status()`
- `get_metadata(path, full_check?)`
- `build_timeline(ref, start_time?, end_time?, types?, page?, page_size?)`
- `get_system_status()`: CPU, RAM, VRAM, temperatura, disco, cache e limites atuais.
- `get_capabilities(area?, details?)`: O que funciona nesta máquina, por área: working, partial, unavailable e o motivo.
- `list_integrations()`: Programas externos: caminho, uso e situação (working|failed|found|unavailable).
- `list_plugins()`: Plugins de áudio encontrados nas pastas padrão, por formato.
- `run_diagnostics(only?)`: Testa de verdade cada integração (codifica, abre, converte) e guarda o resultado.
- `backup(label?)`: Copia banco e configuração. Projetos ficam na pasta do estúdio, com versões próprias.
- `list_backups()`
- `restore_backup(name)`: Restaura o banco. O estado atual é copiado antes, então a restauração é reversível.
