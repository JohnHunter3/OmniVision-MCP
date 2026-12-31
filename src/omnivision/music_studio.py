"""Produção musical: composição por gênero, MIDI, projeto REAPER, mixagem, master e crítica, com o SONORA quando instalado; gêneros e MIDI também sem ele."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import math
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Callable

from . import host, projects, theory
from .bridges import composer
from .core import OmniError, config, current_job, heavy_slot, local_path, log, report, run, safe_output, safe_path

BRIDGE = Path(__file__).parent / "bridges/sonora_bridge.py"
MODES = ("maior", "menor", "menor harmonica", "dorico", "frigio", "lidio", "mixolidio", "penta menor", "penta maior", "blues")


class StudioError(OmniError):
    """Falha técnica do estúdio externo, diferente de um pedido recusado por ele. bridge=True: a ponte inteira não roda;
    False: só aquela ação respondeu errado."""

    def __init__(self, message: str, bridge: bool = True):
        super().__init__(message)
        self.bridge = bridge


REFUSALS = ("ValueError", "SystemExit", "ReaperError")  # recusas e falhas que o estúdio explica; o resto vai só para o log
PATH_RE = re.compile(r"(?<![\w.])(?:~|/)(?:[^\s:'\"/]+/)*[^\s:'\"/]+")


def _files(*paths) -> bool:
    return all(isinstance(p, str) and Path(p).is_file() and Path(p).stat().st_size > 0 for p in paths)


def _recipes(r: dict) -> bool:
    found = r.get("with_recipe")
    return (isinstance(found, dict) and bool(found) and isinstance(r.get("profiles_only"), list)
            and all(isinstance(v, dict) and isinstance(v.get("bpm"), (int, float)) and v["bpm"] > 0 and isinstance(v.get("mode"), str)
                    and isinstance(v.get("roles"), list) and v["roles"] for v in found.values()))


# o que cada ação da ponte tem de devolver para contar como sucesso
CONTRACTS: dict[str, Callable[[dict], bool]] = {
    "genres": _recipes,
    "profile": lambda r: isinstance(r.get("profile"), dict),
    "search": lambda r: isinstance(r.get("results"), list),
    "catalog": lambda r: isinstance(r.get("total"), int) and isinstance(r.get("items"), list),
    "midi": lambda r: _files(r.get("midi")) and isinstance(r.get("notes"), int) and r["notes"] > 0 and bool(r.get("tracks")),
    "create": lambda r: _files(r.get("project")) and isinstance(r.get("roles"), dict) and bool(r["roles"]),
    "balance": lambda r: "ajustes_db" in r and "mudas" in r,
    "master": lambda r: (_files(r.get("projeto")) and isinstance(r.get("arquivos"), list) and bool(r["arquivos"]) and _files(*r["arquivos"])
                         and {"antes", "depois", "diagnostico", "passagens", "sem_master"} <= set(r)),
    "render": lambda r: isinstance(r.get("files"), list) and bool(r["files"]) and _files(*r["files"]),
    "query": lambda r: isinstance(r.get("tracks"), list),
    "export_midi": lambda r: _files(r.get("midi")) and isinstance(r.get("notes"), int),
    "critique": lambda r: isinstance(r.get("aprovado_tecnicamente"), bool) and isinstance(r.get("falhas"), list) and isinstance(r.get("avisos"), list) and "nao_avaliado" in r,
}


FIX = {"sonora": "instale o SONORA e aponte `sonora_dir` para a pasta que contém o executável `sonora`",
       "reaper": "instale o REAPER (https://www.reaper.fm) e deixe `reaper` no PATH",
       "librosa": "reinstale o OmniVision (dependência Python)", "ffmpeg": "instale o ffmpeg", "ffprobe": "instale o ffmpeg (traz o ffprobe)",
       "audio-tagger": "omnivision models install audio-tagger"}
# o que cada operação musical precisa; a lista tem de cobrir ops.REGISTRY["music"] (há um teste para isso)
ANALYSIS = ("ffmpeg", "ffprobe", "librosa")
NEEDS: dict[str, tuple[str, ...]] = {
    "analyze_music": ANALYSIS, "detect_instruments": ("ffmpeg", "ffprobe", "audio-tagger"), "analyze_music_detail": ANALYSIS,
    "melody_to_midi": ANALYSIS, "analyze_mix": ANALYSIS, "analyze_mastering": ANALYSIS,
    "export_reaper": ANALYSIS,  # grava arquivos para abrir depois; não controla o REAPER
    "list_genres": (), "genre_profile": (), "generate_midi": (), "preview_midi": (), "music_version": (),
    "music_listening_sheet": ("ffmpeg", "ffprobe"),
    "search_instruments": ("sonora",), "plugin_catalog": ("sonora",), "critique_music": ("sonora", "ffmpeg"),
    "create_music_project": ("sonora", "reaper", "ffmpeg"), "mix_music": ("sonora", "reaper", "ffmpeg"), "master_music": ("sonora", "reaper", "ffmpeg"),
    "inspect_reaper": ("sonora", "reaper"), "render_reaper": ("sonora", "reaper"), "export_music_midi": ("sonora", "reaper")}
STUDIO_OPS = tuple(n for n, needs in NEEDS.items() if "sonora" in needs)


def _launcher() -> Path:
    return config().sonora_dir / "sonora"


def sonora_problem() -> str:
    """Vazio quando o lançador pode ser chamado. Barato: não abre nenhum processo."""
    exe = _launcher()
    if not exe.is_file():
        return "executável do SONORA não encontrado"
    if not os.access(exe, os.X_OK):
        return "executável do SONORA sem permissão de execução"
    # o SONORA importa o estúdio de um caminho fixo na pasta pessoal; sem ele nenhuma ação dele roda
    if (config().sonora_dir / "core/sonora/reaper.py").is_file() and not (Path.home() / "Music/Production/_tools/studio.py").is_file():
        return "o SONORA exige ~/Music/Production/_tools/studio.py, que não existe (ele não usa `music_studio_dir`)"
    return ""


def available() -> bool:
    return not sonora_problem()


def missing(operation: str) -> list[str]:
    """Componentes ausentes para uma operação musical."""
    from . import capabilities, models
    have = {"sonora": available, "reaper": lambda: bool(capabilities.program("reaper")), "ffmpeg": lambda: bool(host.find_program("ffmpeg")), "ffprobe": lambda: bool(host.find_program("ffprobe")),
            "librosa": lambda: importlib.util.find_spec("librosa") is not None, "audio-tagger": lambda: models.path_of("audio-tagger") is not None}
    return [n for n in NEEDS.get(operation, ()) if not have[n]()]


def how_to_fix(components: list[str]) -> str:
    return "; ".join(f"{sonora_problem()}: {FIX[c]}" if c == "sonora" else FIX[c] for c in components)


def require(operation: str) -> None:
    """Mesma mensagem para quem executa agora e para quem tenta enfileirar. Só cita como alternativa o que roda aqui."""
    if gone := missing(operation):
        works = [label for op, label in (("analyze_music", "análise musical"), ("list_genres", "gêneros"), ("generate_midi", "composição em MIDI"))
                 if op != operation and not missing(op)]
        tail = f" Continuam disponíveis: {', '.join(works)}." if works else ""
        raise OmniError(f"{operation} indisponível. {how_to_fix(gone)}.{tail}")


def _ask(action: str, timeout: int = 300, heavy: bool = False, **spec) -> dict:
    """Pergunta ao SONORA num processo separado, cancelável. O detalhe de uma falha vai para o log local, não para o cliente."""
    if problem := sonora_problem():
        raise StudioError(f"{problem[0].upper()}{problem[1:]}. {FIX['sonora'][0].upper()}{FIX['sonora'][1:]}.")
    config().cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=config().cache_dir) as d:
        ask, answer = Path(d) / "ask.json", Path(d) / "answer.json"
        ask.write_text(json.dumps({"action": action, **spec}, ensure_ascii=False, default=str), encoding="utf-8")
        cmd = [str(_launcher()), "python", str(BRIDGE), str(ask), str(answer)]
        env = os.environ | {"OMNIVISION_MUSIC_STUDIO_DIR": str(config().music_studio_dir)}
        try:
            with heavy_slot() if heavy else contextlib.nullcontext():
                p = run(cmd, timeout=timeout, check=False, env=env)
        except OSError as exc:
            raise StudioError(f"Não foi possível iniciar o SONORA ({type(exc).__name__}).") from exc
        except OmniError as exc:
            current_job.get().check()  # cancelamento e prazo do pedido continuam sendo o que são
            raise StudioError(str(exc)) from exc  # só o estúdio travou
        try:
            out = json.loads(answer.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out = None
        envelope = isinstance(out, dict) and ("ok" in out) != ("error" in out)
        if p.returncode != 0 or not envelope:
            log().warning("sonora %s: código %s, %s", action, p.returncode, p.stderr.decode(errors="replace")[-2000:])
            raise StudioError(f"O SONORA falhou em '{action}' (código {p.returncode}"
                              f"{'' if envelope else ', resposta inválida'}); detalhes no log local.")
        if "error" in out:
            text = str(out["error"])
            kind = text.split(":", 1)[0]
            if kind in REFUSALS:
                raise OmniError(f"Estúdio musical: {PATH_RE.sub('<caminho>', text)[:400]}")
            log().warning("sonora %s: %s", action, text[:2000])
            raise StudioError(f"O SONORA falhou em '{action}' ({kind[:60] if kind.isidentifier() else 'erro interno'}); detalhes no log local.", bridge=False)
        result = out["ok"]
        if not isinstance(result, dict) or not CONTRACTS.get(action, lambda _: True)(result):
            log().warning("sonora %s: resposta fora do contrato: %s", action, str(result)[:1000])
            raise StudioError(f"O SONORA respondeu a '{action}' com um resultado inválido ou sem o arquivo prometido.", bridge=False)
    return result


def _brief(genre: str, bpm, key: str, mode: str, bars: int, progression, seed: int) -> dict:
    if not genre:
        raise OmniError("Informe o gênero (veja list_genres).")
    if bpm is not None and not 40 <= bpm <= 240:
        raise OmniError("bpm deve ficar entre 40 e 240.")
    if not 4 <= bars <= 256:
        raise OmniError("bars deve ficar entre 4 e 256.")
    if mode and mode not in MODES:
        raise OmniError(f"mode inválido. Use: {', '.join(MODES)}.")
    note = key.strip()[:1].upper() + key.strip()[1:]
    if note and note not in ("C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb", "G", "G#", "Ab", "A", "A#", "Bb", "B"):
        raise OmniError("key deve ser uma nota: C, C#, Db, D... B.")
    return {"genre": genre, "bpm": bpm, "key": note, "mode": mode, "bars": bars, "progression": progression, "seed": seed}


def _place(project: str, area: str, name: str) -> Path:
    if project:
        return projects.out_file(project, area, name)
    stem, ext = Path(name).stem, Path(name).suffix
    base = config().exports_dir / "musica"
    out = next(p for i in range(1, 1000) if not (p := base / (f"{stem}{ext}" if i == 1 else f"{stem}_{i}{ext}")).exists())
    return safe_output(out)


def _portable_genres() -> dict:
    return {"with_recipe": {k: {"bpm": v[1], "mode": v[2], "groove": v[4] if isinstance(v[4], str) else "4x4", "roles": list(v[8])}
                            for k, v in composer.GENRES.items()},
            "profiles_only": [], "engine": "omnivision",
            "note": "Sem o SONORA: só os gêneros com receita de composição. Os perfis de estilo extras vêm dele."}


def _either(studio: Callable[[], dict], portable: Callable[[], dict]) -> dict:
    """O SONORA quando ele roda; senão o que o pacote sabe fazer, dizendo qual foi usado."""
    if not available():
        return portable()
    try:
        return studio() | {"engine": "sonora"}
    except StudioError as exc:
        return portable() | {"warning": f"{exc} Usado o compositor do OmniVision."}


def list_genres() -> dict:
    """Gêneros com receita completa de composição e os que só têm perfil de estilo."""
    return _either(lambda: _ask("genres", 60), _portable_genres)


def genre_profile(genre: str) -> dict:
    """BPM, groove, harmonia, timbres, forma e o que evitar num gênero, com a confiança da fonte."""
    def portable() -> dict:
        try:
            _, g = composer.recipe(genre)
            progressions = [[c["nome"] for c in composer.progression(0, p, theory)] for p in g[3]]
        except ValueError as exc:
            raise OmniError(str(exc)) from None
        return {"recipe": {"bpm": g[1], "mode": g[2], "progressions": progressions, "swing": g[5], "harmony": g[6], "bass": g[7], "searches": g[8]},
                "engine": "omnivision", "note": "Perfil de estilo (fontes, groove, o que evitar) vem do SONORA, ausente: só a receita de composição."}
    return _either(lambda: _ask("profile", 60, genre=genre), portable)


def search_instruments(query: str, genre: str = "", role: str = "", limit: int = 6) -> dict:
    """Timbres instalados para um papel, ordenados pelo som medido, pelo gênero, pelas preferências e pela repetição recente."""
    return _ask("search", 180, query=query, genre=genre or None, role=role or None, n=max(1, min(limit, 20)))


def plugin_catalog(query: str = "", category: str = "", format: str = "", limit: int = 30, offset: int = 0) -> dict:
    """Catálogo de instrumentos: fabricante, formato, categoria, preset, caminho e se o som já foi conferido."""
    return _ask("catalog", 60, query=query, category=category, format=format, limit=max(1, min(limit, 200)), offset=max(0, offset))


def generate_midi(genre: str, bpm: float | None = None, key: str = "", mode: str = "", bars: int = 16, progression: str = "", seed: int = 1,
                  humanize: bool = True, project: str = "", name: str = "") -> dict:
    """Composição original em MIDI (uma faixa por papel), sem abrir o REAPER."""
    spec = _brief(genre, bpm, key, mode, bars, progression, seed)
    out = _place(project, "editable", f"{projects.slug(name or f'{genre}_{seed}')}.mid")

    def portable() -> dict:
        try:
            song = composer.compose(spec | {"humanize": humanize}, theory)
        except (ValueError, KeyError) as exc:
            raise OmniError(f"Não foi possível compor: {exc}") from None
        target = _place(project, "editable", out.name) if out.exists() else out
        notes = theory.write_midi(song, target)
        return {"midi": str(target), "notes": notes, **{k: v for k, v in song.items() if k not in ("tracks", "marks")},
                "tracks": {k: len(v) for k, v in song["tracks"].items()}, "engine": "omnivision"}

    return _either(lambda: _ask("midi", 90, humanize=humanize, out=out, **spec), portable)


def create_music_project(genre: str, title: str = "", bpm: float | None = None, key: str = "", mode: str = "", bars: int = 16, progression: str = "",
                         seed: int = 1, instruments: dict | None = None, queries: dict | None = None, tracks: list[dict] | None = None,
                         mix: bool = True, master: bool = True, target_lufs: float | None = None, register: bool = False, project: str = "") -> dict:
    """Música original como projeto REAPER editável, mixada e masterizada.

    instruments fixa o timbre por papel; queries troca a busca; tracks=[{name, role, instrument, notes:[[início, duração, nota, força]]}]
    monta uma composição pronta. register=True grava a paleta no histórico do estúdio, que impede repetir timbres nas próximas músicas.
    """
    spec = _brief(genre, bpm, key, mode, bars, progression, seed)
    title = title or f"{genre} {seed}"
    for i, t in enumerate(tracks or []):
        if not t.get("name") or not t.get("notes") or any(len(n) != 4 or n[1] <= 0 or n[0] < 0 or not 0 <= n[2] <= 127 or not 1 <= n[3] <= 127 for n in t["notes"]):
            raise OmniError(f"tracks[{i}] precisa de name e notes [[início, duração, nota 0-127, força 1-127], ...].")
    if sum(len(t["notes"]) for t in tracks or []) > 20000:
        raise OmniError("Notas demais (limite de 20 mil).")
    began, base = time.monotonic(), projects.slug(title)
    report(0.05, "compondo e montando no REAPER")
    rpp = _place(project, "editable", f"{base}.rpp")
    out = _ask("create", 700, True, title=title, instruments=instruments, queries=queries, tracks=tracks, register=register, out=rpp, **spec)
    roles, out["original_project"] = out.pop("roles"), str(rpp)
    if mix:
        report(0.4, "equilibrando os volumes")
        out["mix"] = mix_music(str(rpp), roles, genre, project)
        out["project"] = out["mix"]["project"]
    if master:
        report(0.65, "masterizando")
        out["master"] = master_music(out["project"], genre, target_lufs, project=project)
        out["audio"], out["project"] = out["master"]["files"], out["master"]["project"]
        report(0.95, "conferindo")
        out["review"] = critique_music(out["audio"][0], genre, out["project"], roles)
    if project:
        projects.log_event(project, "music", title=title, genre=genre, rpp=out["project"], audio=out.get("audio", []))
    out["seconds"] = round(time.monotonic() - began, 1)
    return out


def _rpp(path: str) -> Path:
    return safe_path(path, {".rpp"})


def mix_music(rpp: str, roles: dict, genre: str = "", project: str = "", vocal: bool = False) -> dict:
    """Equilibra um projeto REAPER pelo volume medido de cada faixa e pelo papel dela; grava outro .rpp."""
    p = _rpp(rpp)
    out = _place(project, "editable", f"{p.stem}_mix.rpp")
    r = _ask("balance", 900, True, rpp=p, roles=roles, genre=genre or None, vocal=vocal, out=out)
    if not out.exists():  # já estava equilibrado: o SONORA não grava nada
        out = p
    return {"project": str(out), "changes_db": r["ajustes_db"], "silent_tracks": r["mudas"], "original": str(p)}


def master_music(rpp: str, genre: str, target_lufs: float | None = None, true_peak_db: float = -1.0, project: str = "", formats: list[str] | None = None) -> dict:
    """Master dentro do próprio projeto REAPER, com volume conforme o gênero e o pico real conferido após o render."""
    p = _rpp(rpp)
    bad = set(formats or []) - {"mp3", "flac", "wav"}
    if bad:
        raise OmniError(f"Formatos aceitos: mp3, flac e wav (recebido: {', '.join(bad)}).")
    out = _place(project, "editable", f"{p.stem}_master.rpp")
    folder = _place(project, "exports", f"{p.stem}_audio")
    r = _ask("master", 1500, True, rpp=p, genre=genre, folder=folder, lufs=target_lufs, tp=true_peak_db, out=out, formats=formats or ["mp3"])
    return {"project": r["projeto"], "files": r["arquivos"], "before": r["antes"], "after": r["depois"], "diagnosis": r["diagnostico"], "passes": r["passagens"], "input_gain_db": r["ganho_de_entrada_db"],
            "unmastered": r["sem_master"], "original": str(p)}


def critique_music(path: str, genre: str, rpp: str = "", roles: dict | None = None, vocal: bool = False, deep: bool = False) -> dict:
    """Crítica técnica com evidências e o que continua dependendo de ouvido humano."""
    p = safe_path(path)
    r = _ask("critique", 600, path=p, genre=genre, rpp=str(_rpp(rpp)) if rpp else None, roles=roles, vocal=vocal, deep=deep)
    return {"technically_ok": r["aprovado_tecnicamente"], "failures": r["falhas"], "warnings": r["avisos"], "needs_human_ears": r["nao_avaliado"]}


def inspect_reaper(rpp: str) -> dict:
    """Faixas, efeitos, envios, automações e regiões de um projeto REAPER, lidos pelo próprio REAPER."""
    return _ask("query", 200, True, rpp=_rpp(rpp))


def render_reaper(rpp: str, stems: bool = False, fmt: str = "wav", project: str = "") -> dict:
    """Renderiza um projeto REAPER inteiro ou faixa por faixa (stems)."""
    p = _rpp(rpp)
    if fmt not in ("wav", "wav32", "mp3"):
        raise OmniError("fmt deve ser wav, wav32 ou mp3.")
    folder = _place(project, "exports", f"{p.stem}_{'stems' if stems else 'render'}")
    return _ask("render", 1000, True, rpp=p, folder=folder, name=None if stems else p.stem, fmt=fmt, stems=stems)


def export_music_midi(rpp: str, project: str = "") -> dict:
    """Exporta as notas de um projeto REAPER para .mid, uma faixa por track."""
    p = _rpp(rpp)
    return _ask("export_midi", 300, True, rpp=p, out=_place(project, "editable", f"{p.stem}.mid"))


# ----------------------------------------------------------------- versões comparáveis (só o compositor próprio)
BRIEF = {"genre": "", "title": "", "intention": "", "references": [], "vocal_space": True, "voice_sections": ["Tema A"], "bpm": None, "key": "",
         "mode": "", "bars": 32, "progression": "", "seed": 1, "locked_roles": [], "locked_sections": []}
ROLES = (*composer.BANDS, "bateria")
EDITS = ("regenerate", "mute", "velocity", "octave", "timbre")
# critérios técnicos fixados antes de medir; nenhum deles julga música
CRITERIA = {"max_clipped_samples": 0, "max_peak_dbfs": -0.95, "max_silence_s": 2.0, "silence_dbfs": -60.0, "max_lead_in_silence_s": 0.5,
            "voice_band_hz": [300, 3400], "min_voice_band_drop_db": 1.0, "max_loudness_difference_lu": 0.5}
NOT_EVALUATED = ["caráter do gênero", "emoção", "naturalidade", "se uma voz cabe de fato (só há medição de banda e de notas)",
                 "graves em caixas reais", "vontade de reutilizar", "mono (a prévia já é mono)"]


def _music_brief(brief: dict) -> dict:
    if unknown := set(brief) - set(BRIEF):
        raise OmniError(f"brief: campos desconhecidos {', '.join(sorted(unknown))}. Aceitos: {', '.join(BRIEF)}.")
    out = {**BRIEF, **brief}
    for key, default in BRIEF.items():
        if isinstance(default, list) and not (isinstance(out[key], list) and all(isinstance(x, str) for x in out[key])):
            raise OmniError(f"brief.{key} deve ser uma lista de textos.")
    if bad := set(out["locked_roles"]) - set(ROLES):
        raise OmniError(f"brief.locked_roles: papel desconhecido {', '.join(sorted(bad))}. Papéis: {', '.join(ROLES)}.")
    spec = _brief(out["genre"], out["bpm"], out["key"], out["mode"], out["bars"], out["progression"], out["seed"])
    return out | {"key": spec["key"]}


def _compose(spec: dict) -> dict:
    try:
        return composer.compose(spec, theory)
    except (ValueError, KeyError) as exc:
        raise OmniError(f"Não foi possível compor: {exc}") from None


def _cell(notes: list, section: dict) -> list:
    """Notas que começam na seção. A folga cobre a humanização, que pode adiantar o ataque em relação ao compasso."""
    a = (section["start_bar"] - 1) * 4 - 0.1
    return [n for n in notes if a <= n[0] < a + section["bars"] * 4]


def _load_plan(path: str) -> dict:
    """Plano de uma versão anterior. É dado vindo de arquivo: tudo o que vira nota ou pasta é conferido."""
    p = safe_path(path, {".json"})
    try:
        plan = json.loads(p.read_text(encoding="utf-8"))
        _music_brief(plan["brief"])
        ok = (plan["schema"] == 1 and 40 <= plan["bpm"] <= 240 and 4 <= plan["bars"] <= 256 and set(plan["tracks"]) <= set(ROLES)
              and isinstance(plan["id"], str) and set(plan["timbres"]) <= set(ROLES)
              and sum(len(v) for v in plan["tracks"].values()) <= 20000
              and all(len(n) == 4 and 0 <= n[0] < plan["bars"] * 4 and 0 < n[1] <= plan["bars"] * 4 and n[2] in range(128) and n[3] in range(1, 128)
                      for v in plan["tracks"].values() for n in v)
              and all(isinstance(s["name"], str) and s["start_bar"] >= 1 and s["bars"] >= 1 for s in plan["sections"]))
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise OmniError(f"Plano de versão inválido: {p.name}")
    plan["tracks"] = {k: sorted(tuple(n) for n in v) for k, v in plan["tracks"].items()}
    return plan


def _apply(plan: dict, edit: dict) -> set[tuple[str, str]]:
    """Altera só as células (papel, seção) pedidas; devolve quais eram o alvo."""
    from . import midi_preview
    brief = plan["brief"]
    op, role = edit.get("op"), edit.get("role")
    if op not in EDITS:
        raise OmniError(f"edit.op inválido. Use: {', '.join(EDITS)}.")
    if role not in plan["tracks"]:
        raise OmniError(f"Papel '{role}' não existe nesta versão. Papéis: {', '.join(plan['tracks'])}.")
    names = [s["name"] for s in plan["sections"]]
    wanted = edit.get("section") or names
    wanted = [wanted] if isinstance(wanted, str) else list(wanted)
    if bad := [n for n in wanted if n not in names]:
        raise OmniError(f"Seção desconhecida: {', '.join(map(str, bad))}. Seções: {', '.join(names)}.")
    if role in brief["locked_roles"] or set(wanted) & set(brief["locked_sections"]):
        raise OmniError(f"'{role}' em {', '.join(wanted)} está travado pelo briefing.")
    target = {(role, n) for n in wanted}
    if op == "timbre":
        if edit.get("timbre") not in midi_preview.TIMBRES or role == "bateria" or edit.get("section"):
            raise OmniError(f"timbre vale para a faixa inteira (não a bateria): {', '.join(midi_preview.TIMBRES)}.")
        plan["timbres"][role] = edit["timbre"]
        return target
    other = []
    if op == "regenerate":
        seed = edit.get("seed")
        if not isinstance(seed, int) or seed < 0:
            raise OmniError("regenerate precisa de seed inteira (>= 0).")
        # mesmos tom, andamento, harmonia e forma: só o conteúdo do papel muda
        song = _compose({"genre": brief["genre"], "bpm": plan["bpm"], "key": plan["key"], "mode": plan["mode"], "bars": plan["bars"],
                         "progression": plan["progression"], "seed": seed, "humanize": True})
        other = song["tracks"].get(role, [])
    elif op == "velocity" and not 0.1 <= float(edit.get("factor", 0)) <= 2:
        raise OmniError("velocity precisa de factor entre 0.1 e 2.")
    elif op == "octave" and (edit.get("shift") not in (-2, -1, 1, 2) or role == "bateria"):
        raise OmniError("octave precisa de shift -2, -1, 1 ou 2 e não vale para a bateria.")
    notes = list(plan["tracks"][role])
    for section in (s for s in plan["sections"] if s["name"] in wanted):
        old = _cell(notes, section)
        if op == "regenerate":
            new = _cell(other, section)
        elif op == "mute":
            new = []
        elif op == "velocity":
            new = [(a, d, p, max(1, min(127, round(v * float(edit["factor"]))))) for a, d, p, v in old]
        else:
            new = [(a, d, max(0, min(127, p + 12 * edit["shift"])), v) for a, d, p, v in old]
        gone = set(old)
        notes = sorted([n for n in notes if n not in gone] + new)
    plan["tracks"][role] = notes
    return target


def _wav(path: str | Path):
    import wave

    import numpy as np
    with wave.open(str(path), "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(np.int32), f.getframerate()


def _db(samples) -> float:
    import numpy as np
    rms = float(np.sqrt(np.mean(np.square(samples / 32767.0)))) if len(samples) else 0.0
    return round(20 * float(np.log10(max(rms, 1e-7))), 2)


def _checks(plan: dict, mix_path: Path, stems: dict, midi: Path, written: int) -> dict:
    """Medições nos arquivos gravados. ok=None: não se aplica a esta versão."""
    import numpy as np

    from . import midi_preview
    mix, rate = _wav(mix_path)
    parts = [_wav(p)[0] for p in stems.values()]
    block = rate // 20
    quiet = [_db(mix[i:i + block]) < CRITERIA["silence_dbfs"] for i in range(0, len(mix), block)]
    runs, run_ = [0], 0
    for q in quiet:
        run_ = run_ + 1 if q else 0
        runs.append(run_)
    lead_in = next((i for i, q in enumerate(quiet) if not q), len(quiet))
    clipped = int((np.abs(mix) >= 32767).sum())
    peak = round(20 * float(np.log10(max(int(np.abs(mix).max(initial=0)), 1) / 32767)), 2)
    aligned = all(len(p) == len(mix) for p in parts)
    residual = int(np.abs(sum(parts) - mix).max(initial=0)) if aligned and parts else None
    read = sum(len(n) for _, n in midi_preview.read_midi(midi)[0])

    low, high = CRITERIA["voice_band_hz"]
    voice, lead, lead_notes = [], [], 0
    for s in plan["sections"]:
        a = int((s["start_bar"] - 1) * 4 * 60 / plan["bpm"] * rate)
        piece = mix[a:a + int(s["bars"] * 4 * 60 / plan["bpm"] * rate)]
        spectrum = np.fft.rfft(piece)
        freq = np.fft.rfftfreq(len(piece), 1 / rate)
        spectrum[(freq < low) | (freq > high)] = 0
        level = _db(np.fft.irfft(spectrum, len(piece)))
        notes = len(_cell(plan["tracks"].get("melodia", []), s))
        if plan["brief"]["vocal_space"] and s["name"] in plan["brief"]["voice_sections"]:
            voice.append(level)
            lead_notes += notes
        elif notes:
            lead.append(level)
    drop = round(float(np.mean(lead) - np.mean(voice)), 2) if voice and lead else None

    def item(ok, **values):
        return {"ok": ok, **values}

    return {"clipping": item(clipped <= CRITERIA["max_clipped_samples"], samples=clipped),
            "peak": item(peak <= CRITERIA["max_peak_dbfs"], sample_peak_dbfs=peak),
            "silence": item(max(runs) * block / rate <= CRITERIA["max_silence_s"] and lead_in * block / rate <= CRITERIA["max_lead_in_silence_s"],
                            longest_s=round(max(runs) * block / rate, 2), lead_in_s=round(lead_in * block / rate, 2)),
            "stem_alignment": item(aligned and residual is not None and residual <= len(parts), same_length=aligned, max_sum_residual_lsb=residual),
            "midi_notes": item(read == written, written=written, read_back=read),
            "voice_lead": item(lead_notes == 0 if voice else None, lead_notes_in_voice_sections=lead_notes if voice else None),
            "voice_band": item(None if drop is None else drop >= CRITERIA["min_voice_band_drop_db"], drop_db=drop,
                               voice_sections_dbfs=voice, lead_sections_dbfs=lead)}


def music_version(brief: dict | None = None, parent: str = "", edits: list[dict] | None = None, project: str = "", name: str = "") -> dict:
    """Versão comparável de uma música original: MIDI, prévia sintética, faixas, plan.json e verificações técnicas.

    Nova: brief={genre, intention, references, vocal_space, voice_sections, bpm, key, mode, bars, seed, locked_roles, locked_sections}.
    Derivada: parent=plan.json + edits=[{op: regenerate|mute|velocity|octave|timbre, role, section, seed|factor|shift|timbre}];
    tudo fora do alvo é copiado nota a nota. intention e references são registrados, não interpretados.
    """
    from . import midi_preview
    if bool(brief) == bool(parent):
        raise OmniError("Informe brief (versão nova) ou parent + edits (derivada), um dos dois.")
    if parent:
        if not edits:
            raise OmniError("Uma versão derivada precisa de edits.")
        plan = _load_plan(parent)
        before = {k: list(v) for k, v in plan["tracks"].items()}
        parent_id, targets = plan["id"], set()
        history = [*plan.get("edits", []), *edits]
        for edit in edits:
            targets |= _apply(plan, edit)
    else:
        if edits:
            raise OmniError("edits só vale com parent.")
        asked = _music_brief(brief)
        song = _compose({k: asked[k] for k in ("genre", "bpm", "key", "mode", "bars", "progression", "seed")} | {"humanize": True})
        plan = {"brief": asked, "seed": asked["seed"], "timbres": {}, **{k: song[k] for k in ("bpm", "key", "mode", "bars", "progression", "sections", "tracks")}}
        plan["tracks"] = {k: sorted(v) for k, v in plan["tracks"].items()}  # ordem canônica: comparar não depende da edição
        if asked["vocal_space"]:  # espaço para voz: nenhuma linha principal nas seções de voz
            for s in plan["sections"]:
                if s["name"] in asked["voice_sections"] and "melodia" in plan["tracks"]:
                    gone = set(_cell(plan["tracks"]["melodia"], s))
                    plan["tracks"]["melodia"] = [n for n in plan["tracks"]["melodia"] if n not in gone]
        before, parent_id, targets, history = {}, None, set(), []

    recipe = composer.recipe(plan["brief"]["genre"])[1]
    base = projects.slug(name or plan["brief"]["title"] or plan["brief"]["genre"])
    folder = _place(project, "exports", f"{base}_versao")
    folder.mkdir(parents=True, exist_ok=False)
    midi = folder / "musica.mid"
    written = theory.write_midi({"bpm": plan["bpm"], "bars": plan["bars"], "tracks": plan["tracks"]}, midi)
    tracks, seconds = midi_preview.read_midi(midi)
    rate = 44100
    total = int(round(seconds * rate))
    parts = {role: midi_preview._render(role, notes, total, rate, plan["timbres"].get(role, "")) for role, notes in tracks}
    mix = sum(parts.values())
    loudest = max(float(abs(x).max(initial=0)) for x in (mix, *parts.values()))
    gain = midi_preview.PEAK / loudest if loudest else 0.0
    preview = folder / "previa.wav"
    midi_preview._save(preview, mix * gain, rate)
    stems = {role: midi_preview._save(folder / f"faixa_{projects.slug(role)}.wav", part * gain, rate) for role, part in parts.items()}

    cells = [(r, s) for r in plan["tracks"] for s in plan["sections"]]
    changed = sorted({(r, s["name"]) for r, s in cells if parent_id and _cell(before[r], s) != _cell(plan["tracks"][r], s)})
    changed += sorted((e["role"], "timbre") for e in (edits or []) if e["op"] == "timbre")
    checks = _checks(plan, preview, stems, midi, written)
    if parent_id:
        stray = [f"{r}/{s['name']}" for r, s in cells if (r, s["name"]) not in targets and _cell(before[r], s) != _cell(plan["tracks"][r], s)]
        checks["untouched_preserved"] = {"ok": not stray, "cells_outside_target": len({(r, s["name"]) for r, s in cells} - targets), "changed_outside_target": stray}

    content = json.dumps([plan["tracks"], plan["timbres"], plan["bpm"]], sort_keys=True)
    files = {Path(p).name: {"bytes": Path(p).stat().st_size, "sha256": hashlib.sha256(Path(p).read_bytes()).hexdigest()}
             for p in (midi, preview, *stems.values())}
    plan |= {"schema": 1, "id": hashlib.sha256(content.encode()).hexdigest()[:16], "parent": parent_id, "edits": history, "files": files,
             "instruments": {r: {"wanted": recipe[8].get(r, "").lstrip("="), "preview": "bateria sintética" if r == "bateria" else
                                 f"onda sintética '{plan['timbres'].get(r) or midi_preview.ROLE_TIMBRE.get(r, 'dedilhado')}'"} for r in plan["tracks"]},
             "criteria": CRITERIA, "checks": checks, "human_listening": {"status": "pendente", "scores": None},
             "origin": "Notas geradas pelo compositor do OmniVision e som sintetizado em código: sem amostras, gravações ou vozes.",
             "not_interpreted": [k for k in ("intention", "references") if plan["brief"][k]], "notice": midi_preview.NOTICE}
    manifest = folder / "plan.json"
    manifest.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    if project:
        projects.log_event(project, "music", title=base, plan=str(manifest))
    return {"id": plan["id"], "parent": parent_id, "plan": str(manifest), "midi": str(midi), "preview": str(preview), "stems": stems,
            "seconds": round(seconds, 2), "bpm": plan["bpm"], "key": f"{plan['key']} {plan['mode']}", "changed": [f"{r}/{s}" for r, s in changed],
            "checks": {k: v["ok"] for k, v in checks.items()}, "human_listening": "pendente", "notice": midi_preview.NOTICE}


FICHA = """# Ficha de escuta (A/B)

Ouça A.wav e B.wav inteiros, no mesmo volume do aparelho. Não abra gabarito.json antes de preencher.
São prévias com som sintético: julgue composição e arranjo; timbre e produção não estão representados.
Notas de 1 (ruim) a 5 (ótimo). Campo em branco significa não avaliado.

| Critério | A | B |
|---|---|---|
| Caráter do gênero | | |
| Emoção pedida | | |
| Naturalidade | | |
| Espaço para voz | | |
| Graves | | |
| Vontade de reutilizar | | |

Preferida (A, B ou nenhuma):

O que mudaria:

Avaliador e data:
"""


def music_listening_sheet(version_a: str, version_b: str, project: str = "") -> dict:
    """Pacote A/B para um ouvinte humano: duas prévias no mesmo volume (LUFS), ficha em branco, gabarito separado."""
    from . import audio, midi_preview
    pair = []
    for path in (version_a, version_b):
        plan = _load_plan(path)
        wav = safe_path(local_path(path).resolve().parent / "previa.wav", {".wav"})
        lufs = audio.loudness(str(wav)).get("integrated_lufs")
        if lufs is None:
            raise OmniError("Prévia sem volume mensurável.")
        samples, rate = _wav(wav)
        peak = 20 * math.log10(max(int(abs(samples).max(initial=0)), 1) / 32767)
        pair.append((plan["id"], str(path), samples / 32767, rate, lufs, peak))
    if pair[0][0] == pair[1][0]:
        raise OmniError("As duas versões são iguais: não há o que comparar.")
    target = min(lufs - 1.0 - peak for *_, lufs, peak in pair)  # o mais alto que as duas alcançam sem passar de -1 dBFS
    salt = pair[0][0] + pair[1][0]
    pair.sort(key=lambda v: hashlib.sha256(f"{salt}{v[0]}".encode()).hexdigest())  # ordem sem relação com a idade
    folder = _place(project, "exports", "escuta_ab")
    folder.mkdir(parents=True, exist_ok=False)
    key, measured = {}, {}
    for label, (ident, path, samples, rate, lufs, _) in zip("AB", pair):
        out = folder / f"{label}.wav"
        midi_preview._save(out, samples * 10 ** ((target - lufs) / 20), rate)
        key[label] = {"id": ident, "plan": path}
        measured[label] = audio.loudness(str(out))["integrated_lufs"]
    difference = round(abs(measured["A"] - measured["B"]), 2)
    (folder / "gabarito.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "FICHA.md").write_text(FICHA, encoding="utf-8")
    technical = {"level_match": {"ok": difference <= CRITERIA["max_loudness_difference_lu"], "integrated_lufs": measured, "difference_lu": difference},
                 "not_evaluated": NOT_EVALUATED}
    (folder / "tecnico.json").write_text(json.dumps(technical, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"folder": str(folder), "a": str(folder / "A.wav"), "b": str(folder / "B.wav"), "sheet": str(folder / "FICHA.md"), **technical,
            "human_listening": "pendente"}
