"""Fundação do estúdio: memória, projetos, fila, timeline, render, estilo e qualidade."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from where import SYSTEM_FILE

from omnivision import adaptive, assets, capabilities, captions, color, director, editing, host, jobs, memory, ops, projects, quality, sound, store, styles
from omnivision import timeline as T
from omnivision import typography, workflow
from omnivision.core import OmniError, config
from omnivision.media import get_metadata
from omnivision.render import render


@pytest.fixture(scope="session", autouse=True)
def no_worker(isolated):
    os.environ["OMNIVISION_NO_WORKER"] = "1"


@pytest.fixture(scope="session")
def textures(tmp_path_factory):
    d, out = tmp_path_factory.mktemp("texturas"), []
    for seed in range(4):
        r = np.random.default_rng(seed)
        img = np.full((700, 450, 3), r.integers(40, 200, 3), np.uint8)
        for _ in range(140):
            c = tuple(int(x) for x in r.integers(0, 255, 3))
            x, y, k = int(r.integers(0, 450)), int(r.integers(0, 700)), int(r.integers(6, 60))
            if r.random() < .5:
                cv2.circle(img, (x, y), k // 2, c, -1)
            else:
                cv2.rectangle(img, (x, y), (x + k, y + int(r.integers(6, 80))), c, -1)
        host.write_image(d / f"t{seed}.png", img)
        out.append(str(d / f"t{seed}.png"))
    return out


def out(name):
    folder = config().studio_dir / "testes"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


@pytest.fixture(scope="session")
def edited(textures, isolated):
    """Vídeo com técnicas conhecidas: corte, dissolução, wipe, punch zoom, jump cut."""
    a, b, c, d = textures
    tl = {"fps": 30, "width": 270, "height": 480, "video": [
        {"src": a, "duration": 2, "zoom": [1, 1.15]}, {"src": b, "duration": 2},
        {"src": c, "duration": 2.5, "transition": {"type": "dissolve", "duration": .5}},
        {"src": d, "duration": 2.5, "transition": {"type": "wipe", "duration": .5}},
        {"src": d, "duration": 1.5, "zoom": [1.35, 1.35]}]}
    f = out("tecnicas.mp4")
    render(tl, f, "final", force_cpu=True)
    return str(f)


# ------------------------------------------------------------------------------ memória
def test_memory_feedback_scopes_and_forget():
    r = memory.register_feedback("as legendas estão poluídas, sempre deixe mais simples", domain="comercial")
    assert r["learned"][0]["key"] == "caption.density" and r["learned"][0]["value"] == "low"
    assert memory.pref(memory.get_profile(domain="comercial"), "caption.density") == "low"
    assert memory.pref(memory.get_profile(domain="musical"), "caption.density") is None  # domínios não se misturam
    memory.learn_preference("transition.prefer", ["glitch", "whip"], domain="comercial")
    memory.learn_preference("transition.avoid", ["glitch"], domain="comercial")
    assert memory.pref(memory.get_profile(domain="comercial"), "transition.prefer") == ["whip"]
    assert memory.explain_preference("caption.density", domain="comercial")
    memory.forget(key="caption.density", domain="comercial")
    assert memory.pref(memory.get_profile(domain="comercial"), "caption.density") is None
    with pytest.raises(OmniError):
        memory.remember("inexistente", "x", 1)


def test_backup_and_restore_roundtrip():
    memory.remember("solution", "teste.backup", "antes")
    name = Path(store.backup("teste")["path"]).name
    memory.remember("solution", "teste.backup", "depois")
    store.restore(name)
    assert memory.recall("teste.backup")["items"][0]["value"] == "antes"
    with pytest.raises(OmniError):
        store.restore("../../etc")


def test_backups_in_the_same_second():
    assert len({store.backup()["path"] for _ in range(3)}) == 3


def test_newer_database_is_refused(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setattr(store, "path", lambda: tmp_path / "novo.db")
    con = sqlite3.connect(tmp_path / "novo.db")
    con.execute("PRAGMA user_version=999")
    con.close()
    with pytest.raises(OmniError, match="versão mais nova"):
        with store.db():
            pass


# ------------------------------------------------------------------------------- projetos
def test_project_versions_sources_and_archive(media, textures):
    pid = projects.create_project("Projeto Ação!", "comercial", [media["horizontal"]])["project"]
    assert pid == "projeto-acao"
    with pytest.raises(OmniError):
        projects.create_project("Projeto Ação!")
    one = projects.save_timeline(pid, {"video": [{"src": textures[0], "duration": 1}]})
    projects.save_timeline(pid, {"video": [{"src": textures[1], "duration": 2}]})
    assert one["version"] == 1 and projects.load_timeline(pid)["video"][0]["src"] == textures[1]
    assert projects.restore_version(pid, 1)["version"] == 3  # restaurar não apaga
    assert projects.load_timeline(pid)["video"][0]["src"] == textures[0]
    assert projects.get_project(pid)["sources"][0]["state"] == "ok"
    projects.archive_project(pid)
    with pytest.raises(OmniError):
        projects.get_project(pid)
    projects.archive_project(pid, restore=True)
    with pytest.raises(OmniError):
        projects.folder("../fora")


# -------------------------------------------------------------------------------- timeline
def test_generated_names_do_not_collide():
    assert [projects.create_numbered("vídeo repetido")["project"] for _ in range(3)] == ["video-repetido", "video-repetido-2", "video-repetido-3"]
    with pytest.raises(OmniError, match="Já existe"):
        projects.create_project("vídeo repetido")


def test_timeline_validation_messages(textures):
    ok = {"video": [{"src": textures[0], "duration": 1}, {"src": textures[1], "duration": 1, "transition": {"type": "whip", "duration": 9e-1}}]}
    tl = T.validate(ok)
    assert tl == T.validate(tl)  # idempotente
    for bad, msg in (({"video": []}, "ao menos um clipe"), (ok | {"xyz": 1}, "desconhecidos"), (ok | {"fps": "abc"}, "número"),
                     ({"video": [{"src": textures[0], "transition": "nada"}, {"src": textures[0], "transition": "nada"}]}, "Transição"),
                     ({"video": [{"src": SYSTEM_FILE}]}, "autorizados|suportado"), ({"video": [{"src": "color:red"}]}, "Cor")):
        with pytest.raises(OmniError, match=msg):
            T.validate(bad)


def test_clip_duration_and_unknown_fields(media):
    src = str(media["horizontal"])
    c = T.validate({"video": [{"src": src, "in": 1, "duration": .5}]})["video"][0]
    assert (c["in"], c["out"]) == (1, 1.5)
    c = T.validate({"video": [{"src": src, "duration": .5, "speed": 2}]})
    assert c["video"][0]["out"] == 1 and abs(T.duration(c) - .5) < .04
    with pytest.raises(OmniError, match="contradizem"):
        T.validate({"video": [{"src": src, "in": 0, "out": 2, "duration": 1}]})
    with pytest.raises(OmniError, match=r"video\[0\]: durasion"):
        T.validate({"video": [{"src": src, "durasion": 1}]})


def test_unreadable_captions_are_found_and_fixed(textures):
    words = [{"w": w, "start": .1 + i * .3, "end": .35 + i * .3} for i, w in enumerate("legenda minúscula cinza colada embaixo".split())]
    pid = projects.create_project("ilegivel")["project"]
    projects.save_timeline(pid, {"width": 720, "height": 1280, "video": [{"src": textures[0], "duration": 2}],
                                 "captions": {"style": {"color": "#303030", "accent": "#303030", "outline": "#303030", "size": .4, "position": .95}, "words": words}})
    r = quality.run_quality_cycle(pid, checks=["text"])
    assert "unreadable_captions" in r["rounds"][0]["issues"] and r["score"] > r["rounds"][0]["score"]
    assert not {"unreadable_captions", "text_overlap"} & {i["code"] for i in r["remaining"]}


def test_stacked_lines_are_not_overlapping_text():
    line1, line2 = [.3, .70, .4, .04], [.28, .73, .44, .04]
    assert typography._overlap(line1, line2) > .15 and typography._stacked(line1, line2)
    assert not typography._stacked(line1, [.3, .71, .4, .04])  # quase a mesma altura: colisão
    assert not typography._stacked(line1, [.05, .72, .5, .10])  # tamanhos e alinhamentos diferentes


def test_render_frame_count_cache_and_no_overwrite(textures, media):
    tl = {"width": 270, "height": 480, "video": [{"src": textures[0], "duration": 1.2}, {"src": textures[1], "duration": 1.3, "transition": {
        "type": "dissolve", "duration": .4}}], "audio": [{"src": media["music"], "role": "music"}], "titles": [{"text": "Olá, \"mundo\": 100%", "at": 0}]}
    r = render(tl, out("a.mp4"), "preview")
    m = get_metadata(r["path"], True)
    assert r["frames"] == round((1.2 + 1.3 - .4) * 30) and abs(m["duration_s"] - r["frames"] / 30) < .05
    assert abs(r["audio"]["integrated_lufs"] + 14) < 1.5
    with pytest.raises(OmniError, match="já existe"):
        render(tl, out("a.mp4"), "preview")
    tl["titles"] = []
    assert render(tl, out("b.mp4"), "preview")["segments_reused"] == 3  # só a montagem é refeita
    with pytest.raises(OmniError, match="fora das pastas"):
        render(tl, "/tmp/fora.mp4", "preview")


def test_exports_open_in_real_programs(textures, media):
    pid = projects.create_project("exporta")["project"]
    projects.save_timeline(pid, {"width": 270, "height": 480, "video": [{"src": textures[0], "duration": 1}, {
        "src": media["horizontal"], "in": .5, "out": 1.5, "transition": {"type": "dissolve", "duration": .2}}],
        "overlays": [{"src": textures[2], "at": .2, "duration": .5, "rect": [.5, .1, .4, .3]}],
        "audio": [{"src": media["music"], "role": "music"}], "captions": {"words": [{"w": "oi", "start": 0, "end": .5}]}})
    want = [f for f in ("otio", "edl", "mlt", "kdenlive", "srt", "ass") ] + (["blender"] if capabilities.blender_path() else [])
    files = workflow.export_project(pid, want)["files"]
    frames = round(1.8 * 30)
    back = T.validate(T.from_otio(files["otio"]))
    assert abs(T.duration(back) - 1.8) < .05
    if capabilities.program("melt"):
        r = subprocess.run([host.find_program("melt"), files["mlt"], "-consumer", "xml"], capture_output=True, text=True, timeout=60, encoding="utf-8")
        assert f'out="{frames - 1}"' in r.stdout
    if "blender" in files:
        script = out("ler.py")
        script.write_text("import bpy\ns=bpy.context.scene\nprint('TIRAS',len(s.sequence_editor.strips),s.frame_end)\n", encoding="utf-8")
        r = subprocess.run([capabilities.blender_path(), "-b", files["blender"], "-P", str(script)], capture_output=True, text=True, timeout=90, encoding="utf-8")
        assert f"TIRAS 6 {frames}" in r.stdout, r.stdout[-500:]


# ----------------------------------------------------------------------------------- fila
def test_davinci_delivery_runs_against_a_fake_resolve(media):
    """O Resolve gratuito não aceita automação: o script é executado contra um objeto que registra as chamadas."""
    from types import SimpleNamespace as N
    src = str(media["vertical"])
    pid = projects.create_project("resolve")["project"]
    projects.save_timeline(pid, {"width": 720, "height": 1280, "video": [{"src": src, "in": 2, "duration": 1}, {"src": src, "in": 5, "duration": 1.5}],
                                 "markers": [{"t": 1, "name": "gancho"}]})
    r = workflow.export_project(pid, ["davinci"])["files"]["davinci"]
    movs = list((Path(r["folder"]) / "media").glob("*.mov"))
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name:format=duration", "-of", "csv=p=0", movs[0]], capture_output=True, text=True, encoding="utf-8").stdout
    assert len(movs) == 1 and "dnxhd" in probe and "pcm_s16le" in probe
    back = T.from_otio(r["otio"])
    assert abs(T.duration(back) - 2.5) < .05 and back["video"][0]["src"] == str(movs[0]) and abs(back["video"][0]["in"] - 1) < .05
    calls = []
    log = lambda name, out: lambda *a: (calls.append((name, a)), out)[1]
    tl = N(AddMarker=log("marca", True))
    pool = N(ImportMedia=log("midia", [1]), ImportTimelineFromFile=log("timeline", tl))
    project = N(SetSetting=log("ajuste", True), GetMediaPool=lambda: pool)
    exec(Path(r["script"]).read_text(encoding="utf-8"), {"resolve": N(GetProjectManager=lambda: N(CreateProject=log("projeto", project)))})
    assert [c[0] for c in calls] == ["projeto", "ajuste", "ajuste", "ajuste", "midia", "timeline", "marca"]
    assert calls[-1][1][0] == 30 and Path(calls[5][1][0]).is_file()


def test_workflow_references_failure_and_resume(textures):
    pid = projects.create_project("fluxo")["project"]
    tl = {"video": [{"src": textures[0], "duration": 1}]}
    steps = [{"id": "salva", "operation": "save_timeline", "params": {"project": pid, "tl": tl}},
             {"id": "le", "operation": "load_timeline", "params": {"project": "$salva.project", "version": "$salva.version"}},
             {"id": "falha", "operation": "load_timeline", "params": {"project": pid, "version": 2}, "after": ["le"]},
             {"id": "fim", "operation": "get_edit", "params": {"project": pid}, "after": ["falha"]}]
    wf = jobs.submit_workflow(steps)["workflow_id"]
    jobs.work(idle=.3)
    r = jobs.get_job(wf)
    assert [s["status"] for s in r["steps"]] == ["done", "done", "failed", "blocked"]
    projects.save_timeline(pid, tl)  # a versão 2 passa a existir: retoma só o que faltou
    assert jobs.resume_job(wf)["requeued"] == 2
    jobs.work(idle=.3)
    r = jobs.get_job(wf)
    assert r["status"] == "done" and r["steps"][0]["attempts"] == 1
    with pytest.raises(OmniError, match="circular"):
        jobs.submit_workflow([{"id": "a", "operation": "list_projects", "after": ["b"]}, {"id": "b", "operation": "list_projects", "after": ["a"]}])
    with pytest.raises(OmniError, match="Parâmetros inválidos"):
        jobs.submit("get_project", {"projeto": "x"})


def test_queue_priority_and_cancel():
    a, b = jobs.submit("list_projects", {}, 9)["job_id"], jobs.submit("list_projects", {}, 1)["job_id"]
    c = jobs.submit("list_projects", {})["job_id"]
    jobs.cancel_job(c)
    assert jobs._claim()["id"] == b
    jobs.cancel_job(a)
    assert jobs.get_job(c)["status"] == "cancelled"


def _spawn(extra=None):
    env = {k: v for k, v in os.environ.items() if k != "OMNIVISION_NO_WORKER"} | (extra or {})
    return subprocess.Popen([sys.executable, "-m", "omnivision.cli", "worker"], env=env, **host.own_group())


def _until(jid, states, timeout=40):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with store.db() as con:
            s = con.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()["status"]
        if s in states:
            return s
        time.sleep(.1)
    raise AssertionError(f"{jid} parou em {s}")


def test_killed_worker_resumes_and_running_job_cancels(textures):
    pid = projects.create_project("queda")["project"]
    projects.save_timeline(pid, {"video": [{"src": t, "duration": 4, "zoom": [1, 1.2]} for t in textures]})
    jid = jobs.submit("render_final", {"project": pid})["job_id"]
    w = _spawn()
    _until(jid, {"running"})
    time.sleep(1.5)
    host.kill_tree(w)
    assert jobs.get_job(jid)["status"] == "queued"  # a queda é percebida e a tarefa volta à fila
    w = _spawn()
    _until(jid, {"done"}, 90)
    r = jobs.get_job(jid)
    assert r["attempts"] == 2 and Path(r["result"]["path"]).is_file()
    projects.save_timeline(pid, {"width": 1080, "height": 1920, "video": [{"src": t, "duration": 20, "zoom": [1, 1.3]} for t in textures]})
    jid = jobs.submit("render_final", {"project": pid})["job_id"]
    _spawn()
    _until(jid, {"running"})
    time.sleep(1)
    jobs.cancel_job(jid)
    assert _until(jid, {"cancelled"}, 10)
    assert not list((projects.folder(pid) / "exports").glob(".*part*"))


# -------------------------------------------------------------------------------- análise
def test_editing_style_against_known_edit(edited):
    r = editing.analyze_editing_style(edited)
    near = lambda items, kind, t: any(i["type"] == kind and abs(i.get("time", i.get("start")) - t) < .2 for i in items)
    assert near(r["cuts"], "corte_seco", 2.0) and near(r["cuts"], "punch_zoom", 8.0)
    assert near(r["gradual"], "dissolucao", 3.5) and near(r["gradual"], "wipe_ou_mascara", 5.5)
    assert len(r["cuts"]) == 2 and len(r["gradual"]) == 2  # sem falsos positivos
    assert abs(next(c for c in r["cuts"] if c["type"] == "punch_zoom")["evidence"]["escala"] - 1.35) < .03
    assert abs(r["shots"][0]["zoom_total"] - 1.15) < .02


def test_color_match_and_correction(textures):
    r = color.match_color(textures[0], textures[1], 1.0)
    assert r["distance_after"] < r["distance_before"] * .75
    head = Path(r["lut"]).read_text(encoding="utf-8").splitlines()
    assert head[1] == "LUT_3D_SIZE 33" and len([x for x in head if x[:1].isdigit()]) == 33**3
    tl = {"width": 270, "height": 480, "look": {"lut": r["lut"]}, "video": [{"src": textures[0], "duration": .5}]}
    assert render(tl, out("lut.mp4"), "preview")["frames"] == 15
    assert color.auto_correct(textures[2])["after"]["contrast"] >= color.auto_correct(textures[2])["before"]["contrast"]


def test_identity_lut_keeps_image(textures):
    img = host.read_image(textures[0])
    assert np.abs(color.apply_lut(img, color._grid()).astype(int) - img).max() <= 1


def test_sfx_are_detected_as_what_they_are(tmp_path_factory):
    import soundfile as sf
    d = tmp_path_factory.mktemp("sfx")
    y = np.random.default_rng(0).normal(size=(12 * sound.SR, 2)).astype(np.float32) * 2e-4
    truth = {"impact": 1.0, "whoosh": 4.0, "riser": 6.0, "bass_drop": 9.5}
    for k, at in truth.items():
        s = sound.synth(k)
        i = int(at * sound.SR)
        y[i:i + len(s)] += s[:len(y) - i] * .7
    sf.write(d / "sons.wav", y, sound.SR)
    ev = sound.detect_sound_design(str(d / "sons.wav"))["events"]
    for k, at in truth.items():
        assert any(e["type"] == k and abs(e["start"] - at) < .45 for e in ev), (k, ev)


def test_typography_reads_style(media):
    r = typography.analyze_typography(media["vertical"])
    big = max(r["items"], key=lambda i: i["height_pct"])
    assert "OFERTA" in " ".join(i["text"] for i in r["items"]).upper()
    assert big["contrast"] > 3 and r["summary"]["main_colors"]


# ---------------------------------------------------------------------------------- estilo
def test_style_extract_apply_merge(edited, media):
    st = styles.extract_style(edited, "teste-estilo")
    assert {"dissolve", "wipe"} <= set(st["transitions"]["types"]) and .2 < st["zoom"]["amount"] < .4
    assert styles.save_style("teste-estilo", st)["version"] == 2
    tl = {"width": 270, "height": 480, "video": [{"src": media["horizontal"]}, {"src": media["fade"]}]}
    memory.learn_preference("transition.avoid", ["wipe"], domain="experimental")
    r = styles.apply_style(tl, "teste-estilo", domain="experimental")
    kinds = r["summary"]["transitions"]
    assert r["summary"]["clips"] > 2 and "wipe" not in kinds  # preferência do usuário vence a referência
    assert styles.compare_styles(st, st)["overall"] == 1.0
    mix = styles.merge_styles(st, {"name": "b", "pacing": {"shot_median_s": 5.0}}, .5)
    assert st["pacing"]["shot_median_s"] < mix["pacing"]["shot_median_s"] < 5
    assert styles.generate_edit_plan(mix, {"duration_s": 20})["steps"]
    styles.delete_style("teste-estilo")
    with pytest.raises(OmniError):
        styles.get_style("teste-estilo")


# -------------------------------------------------------------------------------- direção
def test_brief_and_script_keep_every_point():
    b = director.create_brief("Reel de 20 segundos para vender consórcio, elegante", duration_s=25)["brief"]
    assert (b["format"], b["duration_s"], b["goal"], b["tone"]) == ("reels", 25, "vender", "elegante")
    points = ["Paga aluguel?", "Sem juros", "Cabe no bolso", "Prazo livre"]
    for cta in ("", "Comente SIMULAR"):
        s = director.generate_script(b | {"cta": cta}, points)
        text = " ".join(x["text"] for x in s["blocks"])
        assert all(p in text for p in points) and cta in text
        assert abs(s["blocks"][-1]["end"] - 25) < .2
    assert director.generate_storyboard(s)["shots"] and director.production_plan(b, s)["checklist"]


def test_variations_keep_the_briefing(textures):
    pid = projects.create_project("variações", "", textures)["project"]
    workflow.start_edit(pid, {"format": "quadrado", "duration_s": 8})
    r = director.create_variations(pid)["variations"]
    assert len({v["variation"] for v in r}) == len(r) >= 3
    assert all(v["duration_s"] <= 10 and v["resolution"] == "1080x1080" for v in r), r


def test_montage_fills_target_and_interleaves(textures):
    r = director.generate_timeline(textures[:3], {"format": "reels", "duration_s": 6}, {"pacing": {"shot_median_s": .8}})
    clips = r["timeline"]["video"]
    assert abs(r["summary"]["duration_s"] - 6) < 1
    if get_metadata(textures[0])["type"] == "video":
        assert {c["src"] for c in clips} == set(map(str, textures[:3]))
        assert all(a["src"] != b["src"] for a, b in zip(clips, clips[1:]))


def test_music_sync_moves_cuts_to_beats(textures, media):
    tl = {"width": 270, "height": 480, "video": [{"src": textures[i % 4], "duration": 1.13} for i in range(6)]}
    r = director.synchronize_music(tl, media["music"])
    assert abs(r["bpm"] - 120) < 2 and r["on_beat_after"] == r["cuts"] == 5
    assert sum(a["role"] == "music" for a in r["timeline"]["audio"]) == 1


def test_reframe_follows_the_subject(tmp_path_factory):
    d = tmp_path_factory.mktemp("foco")
    img = np.full((720, 1280, 3), 235, np.uint8)
    cv2.circle(img, (1050, 360), 150, (20, 20, 200), -1)
    host.write_image(d / "assunto.png", img)
    r = director.auto_reframe({"video": [{"src": str(d / "assunto.png"), "duration": 1}]}, "reels")
    assert r["clips"][0]["focus"][0] > .8 and (r["timeline"]["width"], r["timeline"]["height"]) == (1080, 1920)


def test_sound_plan_follows_transitions(textures):
    tl = {"video": [{"src": textures[0], "duration": 2}, {"src": textures[1], "duration": 2, "transition": {"type": "whip", "duration": .4}},
                    {"src": textures[2], "duration": 2, "transition": {"type": "dissolve", "duration": .4}}]}
    r = sound.plan_sound_design(tl)
    assert len(r["effects"]) == 1 and "whoosh" in r["effects"][0]["why"]
    assert len(sound.plan_sound_design(r["timeline"])["timeline"]["audio"]) == 1  # repetir não duplica


# -------------------------------------------------------------------------------- qualidade
def test_review_detects_and_corrects_known_defects(textures, media):
    """Trecho preto escondido na mídia + texto minúsculo: a revisão acha e o ciclo resolve."""
    black = out("com_preto.mp4")
    render({"width": 270, "height": 480, "video": [{"src": textures[0], "duration": 1.5}, {"src": "color:#000000", "duration": .6}, {
        "src": textures[1], "duration": 1.5}], "audio": [{"src": media["music"], "role": "music"}]}, black, "final", force_cpu=True)
    pid = projects.create_project("defeitos", sources=[str(black)])["project"]
    projects.save_timeline(pid, {"width": 1080, "height": 1920, "video": [{"src": str(black)}]})
    r = quality.run_quality_cycle(pid, iterations=3, checks=["file", "video", "audio"])
    assert "black_frames" in r["rounds"][0]["issues"] and "black_frames" not in [i["code"] for i in r["remaining"]]
    assert r["score"] > r["rounds"][0]["score"] and r["best_version"] == projects.manifest(pid)["timeline_version"]
    assert Path(r["report"]).is_file()


def test_review_finds_audio_defects(tmp_path_factory):
    import soundfile as sf
    d = tmp_path_factory.mktemp("audio ruim")
    t = np.arange(48000 * 4) / 48000
    y = np.clip(np.sin(2 * np.pi * 220 * t) * 3, -1, 1)
    sf.write(d / "clip.wav", np.stack([y, -y], 1), 48000)
    codes = {i["code"] for i in quality.review_render(str(d / "clip.wav"))["technical"]}
    assert {"clipping", "phase", "loudness"} <= codes


HAS_VMAF = b" libvmaf " in subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True).stdout


def test_fidelity_only_for_comparable(edited, media, textures):
    same = quality.fidelity(edited, edited)
    assert same["ssim"] > .999
    assert same["vmaf"] is None and "libvmaf" in same["vmaf_note"] if not HAS_VMAF else same["vmaf"] > 95
    r = quality.compare_versions(edited, media["horizontal"])
    assert r["fidelity_of_b_to_a"]["available"] is False


# ------------------------------------------------------------------------------- acervo etc.
def test_library_index_search_and_dedupe(tmp_path_factory, textures):
    d = tmp_path_factory.mktemp("acervo")
    blue = np.zeros((300, 300, 3), np.uint8)
    blue[:] = (220, 40, 10)
    host.write_image(d / "praia_verao.png", blue)
    host.write_image(d / "copia.png", blue)
    host.write_image(d / "fogo.png", np.full((300, 300, 3), (10, 30, 220), np.uint8))
    assert assets.index_folder(str(d))["indexed"] == 3
    assert assets.index_folder(str(d))["unchanged"] == 3
    assert "azul" in assets.search_assets("imagem com iluminação azul")["items"][0]["tags"]
    assert assets.search_assets("verão")["items"][0]["path"].endswith("praia_verao.png")  # sem acento no nome
    assert len(assets.find_duplicates()["groups"][0]["paths"]) == 2
    (d / "copia.png").unlink()
    assert assets.index_folder(str(d))["removed"] == 1
    with pytest.raises(OmniError):
        assets.index_folder("/etc")


def test_adaptive_needs_evidence_and_learns():
    assert adaptive.recommend("op-x")["recommended"] is None
    for i in range(4):
        adaptive.record("op-x", "rapida", {}, 1, 10, True, score=.9)
        adaptive.record("op-x", "lenta", {}, 5, 10, i % 2 == 0, score=.3)
    assert adaptive.recommend("op-x")["recommended"] == "rapida"
    for s in (1, 1, 1, 1, 9, 9, 9):
        adaptive.record("op-y", "", {}, s, 10, True)
    assert any(r["operation"] == "op-y" for r in adaptive.regressions()["regressions"])


def test_capabilities_are_honest(monkeypatch):
    c = capabilities.get_capabilities()["capabilities"]
    assert c["analysis"]["video"] in ("available", "working")
    monkeypatch.setattr(capabilities, "program", lambda n: None)
    c = capabilities.get_capabilities()["capabilities"]
    assert c["creation"]["blender"]["status"] == "unavailable"
    r = capabilities.run_diagnostics(["ffmpeg", "database", "opentimelineio"])
    assert r["results"]["database"]["ok"] and r["results"]["opentimelineio"]["ok"]


def test_every_operation_has_description_and_alias_target():
    for g, items in ops.REGISTRY.items():
        assert set(ops.describe(g)) == set(items)
    assert all(t in ops.FLAT for t in ops.ALIASES.values())
    with pytest.raises(OmniError, match="Parecidas"):
        ops.run("render_previw", {})


def test_captions_formats_and_corrections():
    words = [{"w": w, "start": i * .4, "end": i * .4 + .35} for i, w in enumerate("Olá, isto é um teste de legenda dinâmica.".split())]
    for f in captions.FORMATS:
        assert "teste" in captions.render(words, f)
    fixed = captions.apply_corrections(words, {"teste": "exemplo"})
    assert fixed[4]["w"] == "exemplo" and fixed[4]["start"] == words[4]["start"]
    evil = captions.render([{"w": "{\\p1}x", "start": 0, "end": 1}], "ass")
    assert "{\\p1}" not in evil  # texto de terceiros não vira comando


def test_json_serializable_reports(edited):
    json.dumps(ops.run("review_render", {"path": edited}))
