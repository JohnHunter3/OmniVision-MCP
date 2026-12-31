"""Testes de integração com FFmpeg/modelos reais sobre mídia sintética."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from omnivision import analyze as az, host
from omnivision import audio, integrations, music, ocr, ops, social, transcribe, video, vision
from omnivision.core import (Job, OmniError, cache_clean, cache_status, cached, current_job, run,
                             safe_path)
from omnivision.media import extract_frame, get_metadata


def test_metadata_vertical(media):
    m = get_metadata(media["vertical"])
    assert m["video"]["orientation"] == "vertical" and m["video"]["width"] == 1080
    assert m["duration_s"] == pytest.approx(9.0, abs=0.1)
    assert m["audio_tracks"][0]["codec"] == "aac" and m["integrity"]["ok"]


def test_metadata_variants(media):
    assert get_metadata(media["noaudio"])["audio_tracks"] == []
    assert get_metadata(media["music"])["type"] == "audio"
    assert get_metadata(media["image"])["type"] == "image"
    r = get_metadata(media["rotated"])["video"]
    assert r["rotation"] in (90, 270) and (r["width"], r["height"]) == (360, 640)
    assert get_metadata(media["vfr"])["video"]["frame_timing"]["variable"] is True
    assert get_metadata(media["horizontal"])["video"]["frame_timing"]["variable"] is False


@pytest.mark.parametrize("name", ["corrupt", "garbage"])
def test_corrupt_files_fail_cleanly(media, name):
    with pytest.raises(OmniError):
        az.analyze(media[name], "standard")


def test_security(media, tmp_path):
    for bad in ("/etc/passwd", "http://example.com/a.mp4", str(tmp_path / "nao_existe.mp4")):
        with pytest.raises(OmniError):
            safe_path(bad)
    link = Path(media["vertical"]).parent / "atalho.mp4"
    link.symlink_to("/etc/hosts")
    with pytest.raises(OmniError):
        safe_path(link)
    playlist = Path(media["vertical"]).parent / "malicioso.mp4"
    playlist.write_text("#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1:9/x.ts\n#EXT-X-ENDLIST\n", encoding="utf-8")
    with pytest.raises(OmniError):
        get_metadata(str(playlist))


def test_frames_match_timestamps(media):
    colors = []
    for t in (1.5, 4.5, 7.5):
        info = extract_frame(media["vertical"], t, 270)
        assert info["time_s"] == pytest.approx(t, abs=0.05)
        colors.append(host.read_image(info["path"])[10, 10])
    assert colors[0][0] > colors[0][2]  # azul
    assert colors[1][2] > colors[1][0]  # vermelho
    assert colors[2][1] > colors[2][2]  # verde
    assert extract_frame(media["vertical"], 9.0)["time_s"] >= 8.9  # último quadro
    with pytest.raises(OmniError):
        extract_frame(media["vertical"], 100)


def test_rotated_frame_orientation(media):
    img = host.read_image(extract_frame(media["rotated"], 1.0)["path"])
    assert img.shape[0] > img.shape[1]


def test_vfr_real_pts(media):
    a = extract_frame(media["vfr"], 3.05)
    assert a["time_s"] == pytest.approx(3.1, abs=0.06)  # quadros a cada 100 ms no trecho lento


def test_scene_detection(media):
    s = video.detect_scenes(media["vertical"])
    assert [round(c["time"]) for c in s["cuts"]] == [3, 6]
    assert len(s["scenes"]) == 3


def test_black_and_fades(media):
    s = video.detect_scenes(media["fade"])
    assert s["black"] and s["black"][0]["start"] == pytest.approx(0, abs=0.05)
    assert {t["type"] for t in s["transitions"]} >= {"fade_in", "fade_out"}
    assert not s["cuts"]


def test_frozen_and_camera(media):
    assert video.detect_scenes(media["silence"])["frozen"]
    cam = video.camera_motion(media["silence"])
    assert cam["segments"][0]["motion"] == "estática"


def test_contact_sheet_and_compare(media):
    sheet = video.contact_sheet(media["vertical"], [1.0, 4.0, 7.0], columns=3, tile_width=200)
    assert host.read_image(sheet["path"]).shape[1] == 600
    same = video.compare_frames(media["vertical"], 1.0, media["duplicate"], 1.0)
    diff = video.compare_frames(media["vertical"], 1.0, media["vertical"], 4.0)
    assert same["ssim"] > 0.99 > diff["ssim"]


def test_ocr_portuguese_timeline(media):
    texts = ocr.extract_text_timeline(media["vertical"])["texts"]
    joined = " | ".join(t["text"] for t in texts)
    assert "499,90" in joined and "COMPRE AGORA" in joined and "SÓ HOJE" in joined
    assert len(texts) <= 5, joined  # deduplicado
    price = next(t for t in texts if "499" in t["text"])
    assert price["start"] < 0.5 and 1.5 < price["end"] <= 3.0
    assert "valor_monetario" in price["tags"]


def test_audio_measurements(media):
    a = audio.analyze_audio(media["music"])
    assert a["duration_s"] == pytest.approx(16, abs=0.1)
    assert -40 < a["loudness_full_file"]["integrated_lufs"] < -5
    assert a["stereo"]["correlation"] > 0.99 and not a["stereo"]["phase_warning"]
    silent = audio.analyze_audio(media["silence"])
    assert silent["silences"] and silent["silences"][0]["end"] > 3.5


def test_clipping_detected(media, tmp_path_factory):
    out = Path(media["music"]).parent / "clip.wav"
    run(["ffmpeg", "-v", "error", "-y", "-i", media["music"], "-af", "volume=12dB", "-c:a",
         "pcm_s16le", str(out)])
    assert audio.analyze_audio(str(out))["clipping"]["region_count"] > 0


def test_extract_audio_and_images(media):
    for fmt in ("wav", "flac", "mp3"):
        assert Path(audio.extract_audio(media["vertical"], fmt)["path"]).stat().st_size > 1000
    assert audio.render_audio_image(media["music"], "spectrogram")["width"] >= 1280


def test_speech_detection_and_tags(media):
    v = audio.detect_speech(media["vertical"])
    assert v["segments"] and v["segments"][0]["start"] < 1.0
    tags = audio.classify_audio(media["vertical"])
    assert tags["speech_present"]
    assert audio.classify_audio(media["music"])["music_present"]


def test_transcription_and_subtitles(media):
    t = transcribe.transcribe(media["vertical"], "pt")
    text = t["text"].lower()
    assert "promoção" in text and "aproveite" in text, text  # voz sintética (espeak)
    assert t["segments"][0]["words"]
    srt = Path(transcribe.export_subtitles(media["vertical"], "srt", "pt")["path"]).read_text(encoding="utf-8")
    assert "-->" in srt and srt.startswith("1\n")
    assert transcribe.align_transcript(media["vertical"], "Hoje a promoção é especial", "pt")[
        "matched_ratio"] >= 0.6


def test_silence_not_transcribed(media):
    t = transcribe.transcribe(media["silence"])
    assert t["segments"] == [] and "Nenhuma fala" in t["note"]


def test_speakers(media):
    assert transcribe.detect_speakers(media["voice"])["speakers"] == 1


def test_music_bpm_key_chords(media):
    m = music.analyze_music(media["music"])
    assert m["tempo"]["bpm"] == pytest.approx(120, abs=1.5)
    assert m["key"]["key"] in ("C maior", "A menor")
    assert {"C", "G", "Am", "F"} <= {c["chord"] for c in m["chords"]}
    out = music.export_reaper(media["music"])
    assert Path(out["midi"]).read_bytes()[:4] == b"MThd"


def test_objects_runs(media):
    r = vision.detect_objects(media["vertical"], max_frames=3)
    assert len(r["frames"]) == 3 and r["model"].startswith("YOLOX")


def test_full_analysis_timeline_search_cache(media):
    d = az.analyze(media["vertical"], "deep", language="pt")
    assert d["analysis_id"].startswith("ov_") and not d["results"]["warnings"], d["results"]["warnings"]
    kinds = {e["type"] for e in d["events"]}
    assert {"cena", "corte", "fala", "texto", "som"} <= kinds
    t0 = time.monotonic()
    again = az.analyze(media["vertical"], "deep", language="pt")
    assert again["cached"] and time.monotonic() - t0 < 1.0
    hits = az.search(d["analysis_id"], "promocao")["hits"]
    assert hits and hits[0]["type"] == "fala"
    assert az.search(d["analysis_id"], "499")["total"] >= 1
    moment = az.inspect_moment(d["analysis_id"], "4.5")
    assert any("50%" in x for x in moment["text_at_time"]), moment
    page = az.timeline(d["analysis_id"], page_size=5)
    assert page["pages"] > 1 and len(page["events"]) == 5
    assert len(str(az.summarize(d))) < 8000


def test_modes_and_auto(media):
    assert az.analyze(media["noaudio"], "auto", "qual a resolução?")["mode"] == "quick"
    assert az.analyze(media["image"])["results"]["ocr"]["texts"]
    assert az.analyze(media["music"], "deep")["results"]["music"]["tempo"]["bpm"]
    forensic = az.analyze(media["noaudio"], "forensic")
    assert forensic["results"]["metadata"]["integrity"]["checked"] == "completo"
    part = az.analyze(media["vertical"], "quick", start_time="3", end_time="6")
    assert all(2.9 <= t <= 6.1 for t in part["results"]["keyframes_s"])


def test_social_and_compare(media):
    reel = social.analyze_reel(media["vertical"])
    assert reel["cta"]["has_cta"] and reel["hook"]["signals"]["texto_na_tela"]
    assert reel["format"]["platforms"]["instagram_reels"] == ["ok"]
    assert social.suggest_thumbnail(media["vertical"])["candidates"]
    assert social.suggest_clips(media["vertical"], 6)["clips"]
    c = social.compare_videos([media["vertical"], media["duplicate"], media["horizontal"]])
    assert c["pairs"][0]["identical_file"] and not c["pairs"][1]["identical_file"]


def test_edit_exports(media):
    for fmt in integrations.FORMATS:
        r = integrations.export_edit(media["vertical"], fmt)
        assert Path(r["path"]).stat().st_size > 10, fmt
    xml = integrations.export_edit(media["vertical"], "mlt")["path"]
    if melt := host.find_program("melt"):
        run([melt, xml, "-consumer", "xml:" + xml + ".check"])
    with pytest.raises(OmniError):
        integrations.export_edit(media["vertical"], "edl", [[5, 1]])


def test_ops_registry(media):
    assert "detect_objects" in ops.describe()["groups"]["vision"]
    assert ops.run("detect_bpm", {"path": media["music"]})["tempo"]["bpm"]
    with pytest.raises(OmniError):
        ops.run("rm_rf", {})
    with pytest.raises(OmniError):
        ops.run("detect_scenes", {"nope": 1})


def test_concurrent_requests_compute_once(media):
    calls = []

    def compute(_art):
        calls.append(1)
        time.sleep(0.4)
        return {"ok": True}

    p = safe_path(media["horizontal"])
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: cached(p, "concurrency", {}, compute), range(4)))
    assert len(calls) == 1 and sum(hit for _r, hit in results) == 3


def test_cancellation_kills_process():
    job = Job()

    def work():
        current_job.set(job)
        run(["sleep", "30"])

    errors = []
    th = threading.Thread(target=lambda: errors.extend(
        [e] for e in [pytest.raises(OmniError, work)] if e))
    th.start()
    time.sleep(0.3)
    job.cancel.set()
    th.join(3)
    assert not th.is_alive()


def test_interrupted_compute_leaves_no_partial_cache(media):
    p = safe_path(media["horizontal"])

    def boom(_art):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        cached(p, "interrupt", {}, boom)
    assert cached(p, "interrupt", {}, lambda _a: {"v": 1}) == ({"v": 1}, False)


def test_timeout(media):
    with pytest.raises(OmniError, match="Tempo máximo"):
        az.analyze(media["vertical"], "standard", max_processing_time=0.001, max_frames=7)


def test_gpu_failure_falls_back_to_cpu(media, monkeypatch):
    """whisper-cli que falha com a GPU e funciona com -ng."""
    real = transcribe.run

    def run_without_gpu(cmd, *args, **kwargs):
        if "whisper-cli" in Path(cmd[0]).name and "-ng" not in cmd:
            return __import__("subprocess").CompletedProcess(cmd, 1, b"", b"sem GPU")  # como `run(check=False)` devolve uma falha
        return real(cmd, *args, **kwargs)
    monkeypatch.setattr(transcribe, "run", run_without_gpu)
    monkeypatch.setattr(transcribe, "gpu_usable", lambda: True)
    t = transcribe.transcribe(media["voice"], "pt", force=True)
    assert t["device"] == "cpu" and t["segments"]


def test_file_change_invalidates(media):
    src = Path(media["music"]).parent / "muda.wav"
    src.write_bytes(Path(media["music"]).read_bytes())
    a = get_metadata(str(src))
    run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=2", str(src)])
    b = get_metadata(str(src))
    assert a["content_id"] != b["content_id"] and b["duration_s"] == pytest.approx(2, abs=0.1)


def test_subtitle_file_and_embedded_track(media):
    folder = Path(media["vertical"]).parent
    srt = folder / "legenda.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,500\nOlá <i>mundo</i>\n", encoding="utf-8")
    d = az.analyze(str(srt))
    assert d["results"]["metadata"]["type"] == "subtitle"
    assert d["events"] == [{"t": 1.0, "end": 2.5, "type": "legenda", "text": "Olá mundo"}]
    muxed = folder / "com_legenda.mkv"
    run(["ffmpeg", "-v", "error", "-y", "-i", media["noaudio"], "-i", str(srt), "-c", "copy",
         str(muxed)])
    assert az.search(str(muxed), "mundo")["total"] == 1


def test_memory_limit_skips_models_and_is_not_cached(media):
    d = az.analyze(media["vertical"], "standard", max_memory_mb=300, max_frames=5)
    assert any("limite de memória" in w for w in d["results"]["warnings"])
    assert not az.analyze(media["vertical"], "standard", max_memory_mb=300, max_frames=5)["cached"]


def test_cache_lru(tmp_path, monkeypatch):
    """Cache próprio: não depende da ordem nem apaga o que outros testes usam."""
    from omnivision import core
    cfg = core.Config.load()
    cfg.cache_dir = tmp_path / "cache"
    cfg.cache_dir.mkdir()
    monkeypatch.setattr(core, "_config", cfg)
    for i in range(5):
        f = tmp_path / f"{i}.wav"
        f.write_bytes(bytes([i]) * 1000)
        core.cached(f, "teste", {}, lambda art, i=i: (art / "peso.bin").write_bytes(b"x" * 200_000))
    assert cache_status()["files"] == 5
    assert cache_clean(limit_gb=0.0005)["removed"] == 3  # sobram os 2 mais recentes
    assert core.cached(tmp_path / "4.wav", "teste", {}, lambda art: 0)[1] is True
    assert cache_clean(everything=True)["size_mb"] == 0
