"""Produção musical: composição por gênero, MIDI, projeto REAPER, mixagem, master e crítica, usando o SONORA instalado."""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path

from . import projects
from .core import OmniError, config, heavy_slot, report, safe_output, safe_path

BRIDGE = Path(__file__).parent / "bridges/sonora_bridge.py"
MODES = ("maior", "menor", "menor harmonica", "dorico", "frigio", "lidio", "mixolidio", "penta menor", "penta maior", "blues")


def available() -> bool:
    return (config().sonora_dir / "sonora").is_file()


def _ask(action: str, timeout: int = 300, heavy: bool = False, **spec) -> dict:
    """Pergunta ao SONORA num processo separado. Se o tempo acabar, só esse processo é encerrado: o REAPER tem trava própria."""
    exe = config().sonora_dir / "sonora"
    if not exe.is_file():
        raise OmniError(f"SONORA não encontrado em {config().sonora_dir}. Ajuste sonora_dir na configuração; a análise musical funciona sem ele.")
    config().cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=config().cache_dir) as d:
        ask, answer = Path(d) / "ask.json", Path(d) / "answer.json"
        ask.write_text(json.dumps({"action": action, **spec}, ensure_ascii=False, default=str))
        cmd = [str(exe), "python", str(BRIDGE), str(ask), str(answer)]
        try:
            if heavy:
                with heavy_slot():
                    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            else:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise OmniError(f"O estúdio musical não terminou em {timeout} s ({action}).") from exc
        if not answer.exists():
            raise OmniError(f"O estúdio musical falhou em {action}: {p.stderr.strip()[-400:]}")
        out = json.loads(answer.read_text())
    if "error" in out:
        raise OmniError(f"Estúdio musical: {out['error']}")
    return out["ok"]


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


def list_genres() -> dict:
    """Gêneros com receita completa de composição e os que só têm perfil de estilo."""
    return _ask("genres", 60)


def genre_profile(genre: str) -> dict:
    """BPM, groove, harmonia, timbres, forma e o que evitar num gênero, com a confiança da fonte."""
    return _ask("profile", 60, genre=genre)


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
    return _ask("midi", 90, humanize=humanize, out=out, **spec)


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
