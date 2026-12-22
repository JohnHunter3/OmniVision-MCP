# Ferramentas

## Ferramentas MCP

| ferramenta | o que faz |
|---|---|
| `analyze_video` | análise sincronizada; modos `auto`, `quick`, `standard`, `deep`, `forensic`; `start_time`, `end_time`, `max_frames`, `max_processing_time`, `max_memory_mb`, `max_output_tokens` |
| `get_metadata` | metadados e integridade |
| `extract_frames` | imagens nativas MCP ou mosaico |
| `get_timeline` | eventos paginados e filtráveis |
| `search_video` | busca sem diferenciar acentos |
| `inspect_moment` | o que acontece num instante, com quadros |
| `transcribe` | whisper.cpp; exporta srt, vtt, txt, json |
| `analyze_audio` | técnico, sons, música, mix, master; espectrograma |
| `compare_videos` | 2 a 10 arquivos |
| `list_operations` / `run_operation` | todas as operações abaixo |

## Exemplos de pedidos

- "Analise esse vídeo."
- "O que acontece aos 12 segundos?"
- "Em que momento aparece o valor da parcela?"
- "Quais cortes acompanham as batidas?"
- "Compare esses três vídeos e recomende uma sequência."
- "Use este vídeo como referência de edição."

## Exemplo de resposta (`analyze_video`, resumida)

```json
{"analysis_id":"ov_1a2b3c4d5e6f","mode":"standard","media":{"duration_s":9.0,"resolution":"1080x1920"},
 "visual":{"scenes":3,"cuts":2,"cut_times_s":[3.0,6.0]},
 "speech":{"language":"pt","text":"Olá! Hoje a promoção é especial..."},
 "on_screen_text":["00:00.000-00:02.000 OFERTA R$ 499,90"],
 "audio":{"speech_present":true,"music_present":false}}
```

## Operações

### video

- `detect_scenes(path, threshold=22.0, start=0.0, end=None)`
- `detect_transitions(path)`
- `analyze_motion(path, start=0.0, end=None)`
- `analyze_camera_motion(path, start=0.0, end=None)` — Estima pan/tilt/zoom/rotação pela transformação afim entre quadros.
- `compare_frames(path_a, time_a, path_b, time_b)`
- `identify_repeated_elements(path)`

### vision

- `detect_objects(path, max_frames=16, start=0.0, end=None, confidence=0.35)`
- `track_objects(path, start=0.0, end=None, interval=0.5, max_frames=60)`
- `describe_scene(path, time_s, question='')` — Descrição por modelo de visão local (Ollama), quando houver um instalado.
- `analyze_composition(path, max_frames=8, start=0.0, end=None)`
- `analyze_colors(path, max_frames=8, start=0.0, end=None)`
- `analyze_lighting(path, max_frames=8, start=0.0, end=None)`
- `analyze_visual_quality(path, max_frames=8, start=0.0, end=None)`

### text

- `extract_text(path, time_s=0.0)`
- `extract_text_timeline(path, interval=1.0, max_frames=120, start=0.0, end=None)`
- `detect_subtitles(path)` — Legendas queimadas: textos centralizados, na metade inferior, que mudam ao longo do tempo.

### audio

- `extract_audio(path, fmt='wav', start=0.0, end=None)`
- `analyze_audio(path, start=0.0, end=None, silence_db=-45.0, min_silence=0.4)`
- `analyze_loudness(path)` — EBU R128 (LUFS, LRA, true peak) medido pelo ffmpeg.
- `detect_speech(path)`
- `classify_audio(path, window=5.0)` — Rótulos AudioSet por janela (voz, música, instrumentos, efeitos, ambiente).
- `voice_music_balance(path)` — Compara o nível nos trechos com voz e sem voz (indício do equilíbrio voz/trilha).
- `render_audio_image(path, kind='spectrogram')`
- `report_markdown(path)`
- `separate_audio_sources(path, stems='2')` — Separação de fontes com Demucs (ambiente opcional instalado à parte).

### speech

- `transcribe(path, language=None, start=0.0, end=None, force=False)`
- `detect_language(path)`
- `generate_subtitles(path, fmt='srt', language=None, max_chars=42)`
- `align_transcript(path, text, language=None)` — Alinha um roteiro fornecido aos timestamps por palavra da transcrição.
- `detect_speakers(path, num_speakers=-1)`
- `extract_dialogue(path, language=None)`

### music

- `analyze_music(path)`
- `detect_instruments(path)`
- `analyze_mix(path)`
- `analyze_mastering(path)`
- `export_reaper(path)` — Marcadores CSV, ReaScript (tempo + regiões) e MIDI estimado dos acordes.

### social

- `analyze_reel(path)`
- `analyze_hook(path, seconds=3.0)`
- `analyze_pacing(path)`
- `analyze_cta(path)`
- `suggest_clips(path, target_s=30.0, count=3)`
- `suggest_thumbnail(path, count=3)`
- `analyze_caption_readability(path)`
- `analyze_social_format(path)`
- `compare_videos(paths)` — Compara vídeos, áudios e imagens (duplicatas, trechos comuns, qualidade e assunto).

### edit

- `export_edit(path, fmt, segments=None)` — Gera arquivos derivados. `segments` ([[início, fim], ...]) substitui os cortes detectados.
- `providers()` — Capacidades declaradas. Nada é enviado para a nuvem: não há cliente externo implementado.

### system

- `cache_status()`
- `cache_clean(everything=False, limit_gb=None)` — LRU: remove os conteúdos usados há mais tempo até caber no limite.
- `models_status()`
- `get_metadata(path, full_check=False)`
- `build_timeline(ref, start_time=None, end_time=None, types=None, page=1, page_size=60)`

### Aliases

`analyze_waveform`→`analyze_audio`, `analyze_spectrum`→`analyze_audio`, `detect_silence`→`analyze_audio`, `detect_clipping`→`analyze_audio`, `detect_noise`→`analyze_audio`, `detect_audio_events`→`classify_audio`, `get_audio_metadata`→`get_metadata`, `transcribe_audio`→`transcribe`, `transcribe_video`→`transcribe`, `extract_screen_text`→`extract_text_timeline`, `track_text`→`extract_text_timeline`, `detect_bpm`→`analyze_music`, `detect_key`→`analyze_music`, `detect_chords`→`analyze_music`, `detect_beats`→`analyze_music`, `detect_downbeats`→`analyze_music`, `analyze_music_structure`→`analyze_music`, `extract_music_timeline`→`analyze_music`, `analyze_short_video`→`analyze_reel`, `compare_social_videos`→`compare_videos`, `detect_visual_effects`→`detect_transitions`, `analyze_visual`→`analyze_visual_quality`
