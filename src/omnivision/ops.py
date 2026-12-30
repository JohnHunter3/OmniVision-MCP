"""Registro de todas as operações (acessíveis por MCP e CLI sem inflar o contexto)."""

from __future__ import annotations

import contextlib
import difflib
import functools
import inspect
import re
import sys
import time
import types
import typing

from . import adaptive, analyze as az
from . import (assets, audio, blender_scene, campaign, capabilities, captions, color, copilot, design, director,
               editing, extensions, external, highlights, integrations, jobs, localize, media, memory, metrics, midi_preview,
               models, music, music_studio, ocr, perf, projects, providers, quality, render, restore, review, semantics,
               social, sound, store, styles, transcribe, typography, video, vision, voice, workflow)
from .core import OmniError, cache_clean, cache_status

REGISTRY: dict[str, dict] = {
    "generate": {"list_generators": providers.list_generators, "select_generator": providers.select_generator,
                 "generate_asset": providers.generate_asset},
    "campaign": {n: getattr(campaign, n) for n in (
        "define_campaign", "update_campaign", "plan_campaign", "build_campaign", "campaign_status", "approve_piece", "confirm_fact",
        "export_campaign", "verify_campaign_package")},
    "localize": {n: getattr(localize, n) for n in (
        "define_localization", "set_translations", "update_source", "approve_translations", "localization_status",
        "build_localization")},
    "copilot": {"reference_profile": copilot.reference_profile, "propose_openings": copilot.openings,
                "preview_command": copilot.command, "apply_preview": copilot.apply, "cancel_preview": copilot.cancel},
    "restore": {"inspect_audio_damage": restore.inspect_audio_damage, "restore_audio": restore.restore_audio},
    "video":{"analyze_image": lambda path, request="": az.summarize(az.analyze(path, request=request)), "detect_scenes": video.detect_scenes, "detect_transitions": lambda path: {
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
              "render_audio_image": audio.render_audio_image, "measure_av_sync": audio.measure_av_sync, "report_markdown": audio.report_markdown,
              "separate_audio_sources": audio.separate_sources,},
    "external": {"list_remotion_templates": external.list_remotion_templates, "render_remotion": external.render_remotion,
                 "compose_natron": external.compose_natron, "inspect_natron": external.inspect_natron},
    "voice": {"list_voices": voice.list_voices, "narrate": voice.narrate, "clean_voice": voice.clean_voice, "edit_audio": voice.edit_audio,
              "mix_audio": voice.mix_audio, "master_audio": voice.master_audio},
    "speech": {"transcribe": transcribe.transcribe, "detect_language": transcribe.detect_language,
               "generate_subtitles": transcribe.export_subtitles,
               "align_transcript": transcribe.align_transcript,
               "detect_speakers": transcribe.detect_speakers,
               "extract_dialogue": transcribe.extract_dialogue},
    "music": {"analyze_music": music.analyze_music, "detect_instruments": music.detect_instruments,
              "analyze_music_detail": music.analyze_music_detail, "melody_to_midi": music.melody_to_midi, "analyze_mix": music.analyze_mix, "analyze_mastering": music.analyze_mastering,
              "export_reaper": music.export_reaper, "list_genres": music_studio.list_genres, "genre_profile": music_studio.genre_profile,
              "search_instruments": music_studio.search_instruments, "plugin_catalog": music_studio.plugin_catalog,
              "generate_midi": music_studio.generate_midi, "preview_midi": midi_preview.preview_midi,
              "music_version": music_studio.music_version, "music_listening_sheet": music_studio.music_listening_sheet,
              "create_music_project": music_studio.create_music_project,
              "mix_music": music_studio.mix_music, "master_music": music_studio.master_music, "critique_music": music_studio.critique_music,
              "inspect_reaper": music_studio.inspect_reaper, "render_reaper": music_studio.render_reaper, "export_music_midi": music_studio.export_music_midi},
    "social": {"analyze_reel": social.analyze_reel, "analyze_hook": social.analyze_hook,
               "analyze_pacing": social.analyze_pacing, "analyze_cta": social.analyze_cta,
               "suggest_clips": social.suggest_clips, "suggest_thumbnail": social.suggest_thumbnail,
               "analyze_caption_readability": social.analyze_caption_readability,
               "analyze_social_format": social.analyze_social_format},
    "semantic": {"semantic_search": semantics.semantic_search, "describe_content": semantics.describe_content,
                 "analyze_people": semantics.analyze_people, "segment_subject": semantics.segment_subject,
                 "detect_changes": semantics.detect_changes, "spatial_relations": semantics.spatial_relations},
    "style": {"analyze_reference": styles.analyze_reference, "analyze_editing_style": editing.editing_summary,
              "analyze_typography": typography.analyze_typography, "analyze_sound_design": sound.analyze_sound_design,
              "analyze_color_grade": color.analyze_color_grade, "extract_style": styles.extract_style, "save_style": styles.save_style,
              "get_style": styles.get_style, "list_styles": styles.list_styles, "compare_styles": styles.compare_styles,
              "merge_styles": styles.merge_styles, "delete_style": styles.delete_style, "apply_style": styles.apply_style,
              "generate_edit_plan": styles.generate_edit_plan},
    "edit": {"export_edit": integrations.export_edit, "providers": integrations.providers, "generate_timeline": director.generate_timeline,
             "remove_silence": director.remove_silence, "auto_reframe": director.auto_reframe, "synchronize_music": director.synchronize_music,
             "match_color": color.match_color, "auto_correct_color": color.auto_correct, "generate_captions": captions.generate,
             "list_fonts": captions.available_fonts, "make_sfx": sound.make_sfx, "plan_sound_design": sound.plan_sound_design,
             "export_master": render.export_master, "convert_dynamic_range": color.convert_dynamic_range,
             "find_highlights": highlights.find_highlights},
    "blender": {"create_blender_scene": blender_scene.create_blender_scene, "render_blender": blender_scene.render_blender,
                "create_motion_graphics": blender_scene.create_motion_graphics,
                "motion_sequence": blender_scene.motion_sequence, "vignette_over": blender_scene.vignette_over,
                "inspect_blend": blender_scene.inspect_blend,
                "export_scene": blender_scene.export_scene},
    "design": {"create_design": design.create_design, "create_thumbnail": design.create_thumbnail, "create_carousel": design.create_carousel,
               "design_variations": design.design_variations, "validate_design": design.validate_design, "edit_design": design.edit_design,
               "storyboard_sheet": design.storyboard_sheet, "export_design": design.export_design},
    "project": {"create_project": projects.create_project, "list_projects": projects.list_projects, "get_project": projects.get_project,
                "add_sources": projects.add_sources, "start_edit": workflow.start_edit, "get_edit": workflow.get_edit,
                "save_timeline": projects.save_timeline, "load_timeline": projects.load_timeline, "edit_project": workflow.edit_project,
                "correct_captions": workflow.correct_captions, "render_preview": workflow.render_preview, "render_final": workflow.render_final,
                "export_project": workflow.export_project, "review_project": workflow.review_project,
                "create_variations": director.create_variations, "restore_version": projects.restore_version,
                "duplicate_project": projects.duplicate_project, "archive_project": projects.archive_project, "produce": workflow.produce},
    "director": {"create_brief": director.create_brief, "generate_script": director.generate_script,
                 "generate_storyboard": director.generate_storyboard, "production_plan": director.production_plan, "repurpose": director.repurpose,
                 "propose_cuts": director.propose_cuts},
    "quality": {"validate_media": quality.validate_media, "review_render": quality.review_render, "suggest_corrections": quality.suggest_corrections,
                "apply_corrections": quality.apply_corrections, "run_quality_cycle": quality.run_quality_cycle,
                "compare_versions": quality.compare_versions, "fidelity": quality.fidelity},
    "memory": {"remember": memory.remember, "recall": memory.recall, "forget": memory.forget, "learn_preference": memory.learn_preference,
               "register_feedback": memory.register_feedback, "judge_result": memory.judge_result, "get_creative_profile": memory.get_profile,
               "explain_preference": memory.explain_preference, "export_profile": memory.export_profile, "import_profile": memory.import_profile,
               "reset_profile": memory.reset_profile, "suggest_from_versions": memory.suggest_from_versions,
               "undo_preference": memory.undo_preference},
    "metrics": {n: getattr(metrics, n) for n in ("import_metrics", "plan_test", "compare_metrics", "confirm_suggestion")},
    "library": {"index_folder": assets.index_folder, "search_assets": assets.search_assets, "tag_asset": assets.tag_asset,
                "find_duplicates": assets.find_duplicates, "forget_folder": assets.forget_folder, "library_status": assets.library_status,
                "index_content": assets.index_content, "search_content": assets.search_content, "declare_rights": assets.declare_rights},
    "jobs": {"submit_job": jobs.submit, "submit_workflow": jobs.submit_workflow, "get_job": jobs.get_job, "list_jobs": jobs.list_jobs,
             "cancel_job": jobs.cancel_job, "resume_job": jobs.resume_job, "wait_job": jobs.wait, "purge_jobs": jobs.purge},
    "learning": {"recommend_strategy": adaptive.recommend, "experiment": adaptive.experiment, "regressions": adaptive.regressions,
                 "run_history": adaptive.history},
    "extension": {"list_extensions": extensions.list_extensions, "run_extension": extensions.run_extension},
    "review": {n: getattr(review, n) for n in (
        "export_package", "import_package", "relink_media", "set_reviewer_role", "add_comment", "resolve_comment",
        "decide_review", "list_review", "export_review", "import_review")},
    "system": {"cache_status": cache_status, "cache_clean": cache_clean, "models_status": models.status,
               "get_metadata": media.get_metadata, "build_timeline": az.timeline, "get_system_status": perf.system_status,
               "get_capabilities": capabilities.get_capabilities, "list_integrations": capabilities.list_integrations,
               "list_plugins": capabilities.list_plugins, "run_diagnostics": capabilities.run_diagnostics,
               "backup": store.backup, "list_backups": store.list_backups, "restore_backup": store.restore},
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
           "detect_visual_effects": "detect_transitions", "analyze_visual": "analyze_visual_quality",
           "forget_preference": "forget", "approve_result": "judge_result", "reject_result": "judge_result", "edit_video": "edit_project",
           "apply_color_grade": "match_color", "generate_edit_plan_from_style": "generate_edit_plan", "detect_problems": "review_render",
           "search_projects": "list_projects", "list_models": "models_status", "manage_cache": "cache_clean", "get_job_status": "get_job",
           "analyze_social_content": "analyze_reel", "detect_sound_design": "analyze_sound_design",
           "compare_audio": "compare_videos"}
FIXED = {"approve_result": {"approved": True}, "reject_result": {"approved": False}}  # parâmetros implícitos no nome
# consultas e operações que só esperam ou coordenam outras
QUIET = {*REGISTRY["memory"], *REGISTRY["jobs"], *REGISTRY["learning"], "list_projects", "get_project", "get_edit", "produce",
         "get_system_status", "plan_campaign", "campaign_status", "localization_status", "list_extensions", "list_review", "get_capabilities", "cache_status", "models_status", "library_status", "search_assets"}
TOOLS = {"analyze_video", "inspect_moment", "get_timeline", "search_video", "extract_frames", "list_operations", "run_operation"}
LIGHT = 1.0  # operações mais rápidas que isso não entram no histórico de desempenho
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
        gone = music_studio.missing(name) if group == "music" else []
        out[name] = f"({', '.join(params)}) {doc}".strip() + (f" [indisponível: falta {', '.join(gone)}]" if gone else "")
    return out


def find(words: str) -> dict:
    """Operações cujo nome, descrição ou grupo contém as palavras."""
    want = words.lower().split()
    out = {n: d for g in REGISTRY for n, d in describe(g).items() if all(w in f"{g} {n} {d}".lower() for w in want)}
    return out or {"hint": "Nada com essas palavras. Chame list_operations() para ver os grupos."}


def _find(operation: str, params: dict) -> tuple:
    name = ALIASES.get(operation, operation)
    fn = FLAT.get(name)
    if not fn and operation in TOOLS:
        raise OmniError(f"{operation} é uma ferramenta própria: chame-a diretamente.")
    if not fn:
        close = difflib.get_close_matches(operation, [*FLAT, *ALIASES], 3)
        raise OmniError(f"Operação desconhecida: {operation}. " + (f"Parecidas: {', '.join(close)}." if close else "Use list_operations."))
    params = FIXED.get(operation, {}) | params
    if name in music_studio.NEEDS:
        music_studio.require(name)
    try:
        inspect.signature(fn).bind(**params)
    except TypeError as exc:
        raise OmniError(f"Parâmetros inválidos para {name}: {exc}. Aceita: {', '.join(inspect.signature(fn).parameters)}") from exc
    return name, fn, {k: v if v is None and _optional(fn, k) else _typed(name, k, v, _hints(fn).get(k)) for k, v in params.items()}


@functools.lru_cache(maxsize=None)
def _hints(fn) -> dict:
    try:
        return typing.get_type_hints(fn)
    except (NameError, TypeError):  # anotação que só existe para o verificador de tipos
        return {}


def _optional(fn, name: str) -> bool:
    p = inspect.signature(fn).parameters.get(name)
    return p is None or p.default is None


KINDS = {str: "texto", int: "número inteiro", float: "número", bool: "verdadeiro ou falso", list: "lista", dict: "objeto"}


def _typed(operation: str, name: str, value, hint):
    """Confere o tipo de fora do parâmetro. Aceita número onde se pede texto e número escrito como texto."""
    if isinstance(value, str) and "\0" in value:
        raise OmniError(f"{operation}: {name} tem um caractere nulo.")
    if isinstance(value, str) and re.fullmatch(r"\$[\w-]+(?:\.[\w-]+)*", value):
        return value  # referência a um passo anterior do fluxo: o tipo é conferido de novo na execução
    if hint is None and name == "path":
        hint = str
    options = typing.get_args(hint) if typing.get_origin(hint) in (typing.Union, types.UnionType) else (hint,)
    kinds = {typing.get_origin(o) or o for o in options}
    if not kinds <= {*KINDS, type(None)} or type(value) in kinds or type(value) is int and float in kinds:
        return value
    if str in kinds and type(value) in (int, float):
        return str(value)
    if type(value) is str and str not in kinds and kinds & {int, float}:
        with contextlib.suppress(ValueError):
            number = float(value.replace(",", "."))
            if float in kinds or number.is_integer():
                return number if float in kinds else int(number)
    if type(value) is float and int in kinds and value.is_integer():
        return int(value)
    if bool in kinds and value in (0, 1, "0", "1", "true", "false", "True", "False"):
        return value in (1, "1", "true", "True")
    wanted = " ou ".join(KINDS[k] for k in KINDS if k in kinds)
    got = "nada (null)" if value is None else KINDS.get(type(value), type(value).__name__)
    raise OmniError(f"{operation}: {name} deve ser {wanted}; veio {got}.")


def check(operation: str, params: dict) -> None:
    """Confere nome e parâmetros sem executar."""
    _find(operation, params)


def run(operation: str, params: dict, strategy: str = "") -> dict | list:
    name, fn, params = _find(operation, params)
    if name in QUIET:
        return fn(**params)
    with perf.Meter() as m:
        error = ""
        try:
            return fn(**params)
        except OmniError as exc:
            error = str(exc)
            raise
        finally:
            failed = bool(error) or sys.exc_info()[0] is not None
            took = time.monotonic() - m.started
            if strategy or took > LIGHT:
                context = {k: v for k, v in params.items() if isinstance(v, (str, int, float, bool)) and len(str(v)) < 300}
                adaptive.record(name, strategy or params.get("mode") or "", context, took, m.peak_mb, not failed, error)
