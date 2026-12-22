"""Registro de todas as operações (acessíveis por MCP e CLI sem inflar o contexto)."""

from __future__ import annotations

import inspect

from . import analyze as az
from . import audio, integrations, media, models, music, ocr, social, transcribe, video, vision
from .core import OmniError, cache_clean, cache_status

REGISTRY: dict[str, dict] = {
    "video": {"detect_scenes": video.detect_scenes, "detect_transitions": lambda path: {
                  k: video.detect_scenes(path)[k] for k in ("cuts", "transitions", "black", "frozen")},
              "analyze_motion": lambda path, start=0.0, end=None: {
                  "series": video.detect_scenes(path, start=start, end=end)["motion_series"]},
              "analyze_camera_motion": video.camera_motion, "compare_frames": video.compare_frames,
              "identify_repeated_elements": vision.identify_repeated_elements},
    "vision": {"detect_objects": vision.detect_objects, "track_objects": vision.track_objects,
               "describe_scene": vision.describe_scene, "analyze_composition": vision.analyze_composition,
               "analyze_colors": vision.analyze_colors, "analyze_lighting": vision.analyze_lighting,
               "analyze_visual_quality": vision.analyze_visual_quality},
    "text": {"extract_text": ocr.extract_text, "extract_text_timeline": ocr.extract_text_timeline,
             "detect_subtitles": ocr.detect_subtitles},
    "audio": {"extract_audio": audio.extract_audio, "analyze_audio": audio.analyze_audio,
              "analyze_loudness": audio.loudness, "detect_speech": audio.detect_speech,
              "classify_audio": audio.classify_audio, "voice_music_balance": audio.voice_music_balance,
              "render_audio_image": audio.render_audio_image, "report_markdown": audio.report_markdown,
              "separate_audio_sources": audio.separate_sources},
    "speech": {"transcribe": transcribe.transcribe, "detect_language": transcribe.detect_language,
               "generate_subtitles": transcribe.export_subtitles,
               "align_transcript": transcribe.align_transcript,
               "detect_speakers": transcribe.detect_speakers,
               "extract_dialogue": transcribe.extract_dialogue},
    "music": {"analyze_music": music.analyze_music, "detect_instruments": music.detect_instruments,
              "analyze_mix": music.analyze_mix, "analyze_mastering": music.analyze_mastering,
              "export_reaper": music.export_reaper},
    "social": {"analyze_reel": social.analyze_reel, "analyze_hook": social.analyze_hook,
               "analyze_pacing": social.analyze_pacing, "analyze_cta": social.analyze_cta,
               "suggest_clips": social.suggest_clips, "suggest_thumbnail": social.suggest_thumbnail,
               "analyze_caption_readability": social.analyze_caption_readability,
               "analyze_social_format": social.analyze_social_format},
    "edit": {"export_edit": integrations.export_edit, "providers": integrations.providers},
    "system": {"cache_status": cache_status, "cache_clean": cache_clean, "models_status": models.status,
               "get_metadata": media.get_metadata, "build_timeline": az.timeline},
}
FLAT = {name: fn for group in REGISTRY.values() for name, fn in group.items()}
# nomes usados na especificação que são aliases de operações existentes
ALIASES = {"analyze_waveform": "analyze_audio", "analyze_spectrum": "analyze_audio",
           "detect_silence": "analyze_audio", "detect_clipping": "analyze_audio",
           "detect_noise": "analyze_audio", "detect_audio_events": "classify_audio",
           "get_audio_metadata": "get_metadata", "transcribe_audio": "transcribe",
           "transcribe_video": "transcribe", "extract_screen_text": "extract_text_timeline",
           "track_text": "extract_text_timeline", "detect_bpm": "analyze_music",
           "detect_key": "analyze_music", "detect_chords": "analyze_music",
           "detect_beats": "analyze_music", "detect_downbeats": "analyze_music",
           "analyze_music_structure": "analyze_music", "extract_music_timeline": "analyze_music",
           "analyze_short_video": "analyze_reel", "compare_social_videos": "compare_videos",
           "detect_visual_effects": "detect_transitions", "analyze_visual": "analyze_visual_quality"}
FLAT["compare_videos"] = social.compare_videos
REGISTRY["social"]["compare_videos"] = social.compare_videos


def describe(group: str = "") -> dict:
    if not group:
        return {"groups": {g: list(ops) for g, ops in REGISTRY.items()},
                "hint": "Chame list_operations(group) para ver os parâmetros."}
    if group not in REGISTRY:
        raise OmniError(f"Grupo inválido: {', '.join(REGISTRY)}")
    out = {}
    for name, fn in REGISTRY[group].items():
        params = [str(p.replace(annotation=inspect.Parameter.empty))
                  for p in inspect.signature(fn).parameters.values()]
        doc = (fn.__doc__ or "").strip().split("\n")[0] if fn.__name__ != "<lambda>" else ""
        out[name] = f"({', '.join(params)}) {doc}".strip()
    return out


def run(operation: str, params: dict) -> dict | list:
    name = ALIASES.get(operation, operation)
    fn = FLAT.get(name)
    if not fn:
        raise OmniError(f"Operação desconhecida: {operation}. Use list_operations.")
    try:
        inspect.signature(fn).bind(**params)
    except TypeError as exc:
        raise OmniError(f"Parâmetros inválidos para {name}: {exc}") from exc
    return fn(**params)
