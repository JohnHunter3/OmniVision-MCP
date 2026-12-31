"""Highlights: critérios do plano 3.0 (2.1) sobre sessões sintéticas com gabarito."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from omnivision import highlights, ops, projects, transcribe
from omnivision.core import Job, OmniError, current_job

_spec = importlib.util.spec_from_file_location("bench_hl", Path(__file__).parents[1] / "benchmarks/highlights.py")
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


@pytest.fixture(scope="module")
def dev(tmp_path_factory, isolated):
    path = tmp_path_factory.mktemp("hl") / "sessao dev.mp4"
    return str(path), bench.build(path, bench.DEV, bench.DEV_SECONDS, bench.DEV_REPLAYS)


def test_development_session_meets_fixed_criteria(dev):
    path, truth = dev
    r = ops.run("find_highlights", {"path": path, "markers": truth["markers"]})
    s = bench.score(r, truth, bench.DEV_SECONDS)
    assert bench.passed(s), s
    assert len(r["duplicates"]) == 1 and r["duplicates"][0]["in"] <= 233 <= r["duplicates"][0]["out"]
    assert len(r["audio_only_candidates"]) == 3  # picos vazios ficam à vista, fora da montagem
    assert r["highlights"][0]["in"] == 0 and r["highlights"][-1]["out"] == pytest.approx(bench.DEV_SECONDS, abs=0.2)
    second = r["highlights"][1]
    assert second["in"] == pytest.approx(23 - 8, abs=0.5) and second["out"] == pytest.approx(23 + 5, abs=2.5)
    tl = json.loads(Path(r["timeline_file"]).read_text(encoding="utf-8"))
    assert len(tl["video"]) == len(r["highlights"]) and tl["markers"]
    assert r["cost"]["seconds_per_media_hour"] > 0


def test_held_out_session(tmp_path):
    path = tmp_path / "retida.mp4"
    truth = bench.build(path, bench.HELD, bench.HELD_SECONDS, bench.HELD_REPLAYS, size=(480, 270), fps=24, tone=1400.0)
    s = bench.score(highlights.find_highlights(str(path), markers=truth["markers"]), truth, bench.HELD_SECONDS)
    assert bench.passed(s), s


def test_cancelled_event_stays_out_after_resume(dev):
    path, _ = dev
    projects.create_project("hl rejeitar", sources=[path])
    first = highlights.find_highlights(path, project="hl rejeitar")
    replayed = next(h for h in first["highlights"] if h["in"] <= 23 <= h["out"])
    r = highlights.find_highlights(path, project="hl rejeitar", reject=[replayed["id"]])
    assert r["saved"]["version"] == 2
    again = highlights.find_highlights(path, project="hl rejeitar", before=6)  # outra chamada, outros parâmetros
    for t in (23, 233):  # nem o evento nem a repetição dele
        assert not any(w["t"] == pytest.approx(t, abs=0.5) for h in again["highlights"] for w in h["why"]
                       if w["type"] != "audio")
    back = highlights.find_highlights(path, project="hl rejeitar", restore=[replayed["id"]])
    assert any(h["id"] == replayed["id"] for h in back["highlights"])
    with pytest.raises(OmniError, match="desconhecido"):
        highlights.find_highlights(path, reject=["h-nada"])


def test_markers_from_file_and_chapters_survive_the_limit(dev, tmp_path):
    path, _ = dev
    notes = tmp_path / "marcas.txt"
    notes.write_text("00:01:26 chefe\n191.0, fim de fase\n# comentário\n999 fora\n", encoding="utf-8")
    r = highlights.find_highlights(path, markers=str(notes), max_clips=2, order="relevance")
    assert [h["manual"] for h in r["highlights"]] == [True, True]
    assert any("além do fim" in x for x in r["skipped"]) and any("max_clips" in x for x in r["skipped"])
    meta = tmp_path / "cap.txt"
    meta.write_text(";FFMETADATA1\n" + "".join(
        f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={a}\nEND={b}\ntitle={n}\n" for a, b, n in
        ((0, 86000, "Start"), (86000, 200000, "marca"))), encoding="utf-8")
    chaptered = tmp_path / "cap.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-i", str(meta), "-map_metadata", "1", "-map_chapters", "1",
                    "-c", "copy", str(chaptered)], check=True)
    r = highlights.find_highlights(str(chaptered), chapters=True)
    named = [w for h in r["highlights"] for w in h["why"] if w["type"] == "manual"]
    assert [(w["t"], w["name"]) for w in named] == [(86.0, "marca")]


def test_terms_only_in_candidate_windows_and_within_budget(dev, monkeypatch):
    path, _ = dev
    asked = []

    def fake(_path, start=0.0, end=None, **_):  # o Whisper em si é coberto pelos testes de transcrição
        asked.append((start, end))
        words = [{"w": "Vitória!", "start": 98.0, "end": 98.4}] if start <= 98 <= end else []
        return {"segments": [{"words": words}]}

    monkeypatch.setattr(transcribe, "transcribe", fake)
    r = highlights.find_highlights(path, terms=["vitoria"])
    said = next(h for h in r["highlights"] if h["in"] <= 98 <= h["out"])
    assert "term" in {w["type"] for w in said["why"]} and sum(b - a for a, b in asked) < bench.DEV_SECONDS
    r = highlights.find_highlights(path, terms=["vitoria"], max_transcribe=20)
    assert any("orçamento" in x for x in r["skipped"])


def test_no_audio_no_video_and_cancel(tmp_path):
    mute = tmp_path / "mudo.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:r=10:d=20", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(mute)], check=True)
    r = highlights.find_highlights(str(mute))
    assert r["highlights"] == [] and "timeline_file" not in r and not r["source"]["audio"]
    assert highlights.find_highlights(str(mute), markers=[1.0])["highlights"][0]["in"] == 0
    wav = tmp_path / "so.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=3", str(wav)], check=True)
    with pytest.raises(OmniError, match="vídeo"):
        highlights.find_highlights(str(wav))
    job = Job()
    job.cancel.set()
    token = current_job.set(job)
    try:
        with pytest.raises(OmniError, match="cancelado"):
            list(highlights._blocks(mute, ["-f", "rawvideo"], 1, 1000)) and highlights._visual(mute, 20)
    finally:
        current_job.reset(token)


def test_sound_rising_from_digital_silence_is_an_onset(tmp_path):
    clip = tmp_path / "fade.mp4"  # o primeiro bloco fraco não pode esconder o salto seguinte
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:r=10:d=30", "-f", "lavfi", "-i",
                    "aevalsrc='if(lt(t,20),0,if(lt(t,20.25),0.0001,0.5*sin(2*PI*440*t)))':d=30", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-c:a", "flac", "-strict", "-2", str(clip)], check=True)
    r = highlights.find_highlights(str(clip))
    assert r["audio_only_candidates"] == [pytest.approx(20.25, abs=0.3)]
