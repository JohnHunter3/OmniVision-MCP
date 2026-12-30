"""Simulação local coordenador + workers: falhas provocadas, posse com prazo e emendas."""

import copy
import shutil

import pytest

from omnivision import distributed as dist
from omnivision import jobs, render
from omnivision.core import OmniError, config, run, tool


@pytest.fixture(scope="module")
def sources(tmp_path_factory, isolated):
    root = tmp_path_factory.mktemp("dist")
    out = []
    for i, pattern in enumerate(("testsrc2", "smptebars")):
        out.append(root / f"s{i}.mp4")
        run([tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", f"{pattern}=s=320x240:r=24:d=2", "-f", "lavfi",
             "-i", f"sine=f={300 + 200 * i}:d=2", "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt",
             "yuv420p", "-c:a", "aac", str(out[-1])])
    return out


def timeline(sources, speed=1.0):
    a, b = map(str, sources)
    return {"fps": 24, "width": 320, "height": 240,
            "video": [{"src": a, "out": 1.5, "speed": speed},
                      {"src": b, "out": 1.5, "transition": {"type": "dissolve", "duration": 0.25}},
                      {"src": "color:#203040", "duration": 0.5}]}


@pytest.fixture
def work(tmp_path, sources):
    """Plano novo por teste (a velocidade muda a chave, então um teste não reaproveita o do outro)."""
    def make(speed, lease_s=4.0, **sims):
        tasks, blobs = dist.plan(timeline(sources, speed), 320, 240, "final")
        coord = dist.Coordinator(tmp_path / "coord", lease_s)
        coord.submit(tasks)
        pool = [dist.Worker(n, tmp_path / n, sim=s) for n, s in (sims or {"w0": {}, "w1": {}}).items()]
        return tasks, blobs, coord, pool
    return make


def outcomes(coord):
    return [e[2] for e in coord.events]


def test_delivery_matches_simple_render_and_is_not_redone(sources, tmp_path):
    tl = timeline(sources, 1.01)
    studio = config().studio_dir
    result = dist.render_distributed(tl, studio / "dist/a.mp4", tmp_path / "c")
    info = result["distributed"]
    assert info["tasks"] == result["segments"] == result["segments_reused"]  # a chave do cache é a do render
    assert info["bytes_to_workers"] > 0 and info["bytes_from_workers"] > 0
    again = dist.render_distributed(tl, studio / "dist/b.mp4", tmp_path / "c")
    assert again["distributed"]["tasks"] == 0 and again["distributed"]["bytes_to_workers"] == 0
    shutil.rmtree(config().cache_dir / "segments")
    render.render(tl, studio / "dist/simple.mp4")
    check = dist.check_delivery(studio / "dist/a.mp4", result["frames"], 24, studio / "dist/simple.mp4")
    assert check["ok"] and check["different_frames"] == 0 and check["gaps"] == 0, check


def test_dist_tasks_are_invisible_to_ordinary_workers(work):
    tasks, *_ = work(1.02)
    assert jobs._claim() is None and jobs.recover() == 0


def test_interrupted_worker_and_coordinator_restart(work, tmp_path):
    tasks, blobs, coord, pool = work(1.03, w0={"crash": True}, w1={})
    with pytest.raises(OmniError, match="interrompido"):
        coord.run(tasks, blobs, pool, stop_after=1)
    assert "O worker terminou sem responder." in outcomes(coord)
    done = [i for i, s in coord.states([t.id for t in tasks]).items() if s == "done"]
    assert done
    second = dist.Coordinator(tmp_path / "coord", 4.0)  # reinício: só o banco e a pasta
    second.submit(tasks)
    second.run(tasks, blobs, pool)
    redone = {e[0] for e in second.events if e[2] == "accepted"}
    assert not redone & set(done) and redone | set(done) == {t.id for t in tasks}


def test_late_worker_cannot_replace_accepted_result(work):
    tasks, blobs, coord, pool = work(1.04, lease_s=3.0, w0={"stall": 8}, w1={})
    coord.run(tasks, blobs, pool, drain=True)
    assert "prazo vencido" in outcomes(coord)
    late = [e[2] for e in coord.events if e[1] == "w0" and e[2] in ("accepted", "stale", "duplicate")]
    assert late[0] in ("stale", "duplicate")
    assert outcomes(coord).count("accepted") == len(tasks)


def test_slow_but_alive_worker_keeps_the_lease(work):
    tasks, blobs, coord, pool = work(1.05, lease_s=3.0, w0={"sleep": 4.5}, w1={})
    coord.run(tasks, blobs, pool)
    assert "prazo vencido" not in outcomes(coord) and outcomes(coord).count("accepted") == len(tasks)


def test_repeated_answer_wrong_hash_and_stale_attempt(work, tmp_path):
    tasks, blobs, coord, (w, _) = work(1.06)
    ids = [t.id for t in tasks]
    lease = coord.claim(w, ids)
    w.start(lease, blobs, 0.5)
    assert w.proc.wait(60) == 0
    piece = w.folder / "out/piece.mp4"
    sha = dist.sha256(piece)
    assert coord.complete(lease["id"], "outra-tentativa", sha, piece) == "stale"
    assert coord.complete(lease["id"], lease["attempt"], sha, piece) == "accepted"
    assert coord.complete(lease["id"], lease["attempt"], sha, piece) == "duplicate"
    other = tmp_path / "outro.mp4"
    other.write_bytes(piece.read_bytes() + b"x")
    assert coord.complete(lease["id"], lease["attempt"], dist.sha256(other), other) == "stale"
    assert dist.sha256(coord.artifact(lease["id"])) == sha
    second = coord.claim(w, ids)
    assert coord.complete(second["id"], second["attempt"], "0" * 64, piece) == "bad_hash"
    assert coord.states(ids)[second["id"]] == "queued" and not coord.artifact(second["id"]).exists()


def test_corrupt_artifact_is_rejected_until_attempts_end(work):
    tasks, blobs, coord, pool = work(1.07, w0={"corrupt": True})
    with pytest.raises(OmniError, match="bad_hash"):
        coord.run(tasks[:1], blobs, pool)
    assert outcomes(coord).count("bad_hash") == dist.MAX_ATTEMPTS


def test_wrong_input_hash_is_refused_by_the_worker(work, tmp_path):
    tasks, blobs, coord, pool = work(1.08, w0={})
    name = tasks[0].spec["inputs"][0]
    bad = tmp_path / "trocado.mp4"
    bad.write_bytes(b"outro conteudo")
    with pytest.raises(OmniError, match="hash de entrada"):
        coord.run(tasks[:1], {**blobs, name: bad}, pool)


@pytest.mark.parametrize("change, reason", [({"max_pixels": 100}, "capacidade insuficiente"),
                                            ({"version": {"engine": 0}}, "versão incompatível")])
def test_capability_and_version_are_refused(work, change, reason):
    tasks, blobs, coord, pool = work(1.09, w0={})
    for key, value in change.items():
        setattr(pool[0], key, value)
    with pytest.raises(OmniError, match=reason):
        coord.run(tasks, blobs, pool)
    assert pool[0].copied == 0 and set(coord.states([t.id for t in tasks]).values()) == {"blocked"}


def test_cancel_through_the_existing_queue(work):
    tasks, blobs, coord, pool = work(1.10)
    for t in tasks:
        jobs.cancel_job(t.id)
    with pytest.raises(OmniError, match="cancelado"):
        coord.run(tasks, blobs, pool)
    assert not any(coord.artifact(t.id).exists() for t in tasks)


@pytest.mark.parametrize("path, value", [
    (("operation",), "shell"),
    (("version", "engine"), 0),
    (("args", "clips", 0, "src"), "/etc/passwd"),
    (("args", "clips", 0, "focus"), ["0.5';movie=x", 0.5]),
    (("args", "look", "preset"), "x"),
    (("args", "piece", "n"), "10"),
    (("inputs",), ["../x.mp4"]),
])
def test_worker_accepts_only_typed_parameters(sources, path, value):
    spec = copy.deepcopy(dist.plan(timeline(sources), 320, 240, "final")[0][0].spec)
    dist.check_spec(spec)
    node = spec
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    with pytest.raises(OmniError, match="Tarefa recusada"):
        dist.check_spec(spec)


def test_silent_single_worker_is_ended_instead_of_hanging(work, monkeypatch):
    monkeypatch.setattr(dist, "MAX_ATTEMPTS", 1)
    tasks, blobs, coord, pool = work(1.11, lease_s=3.0, w0={"stall": 60})
    with pytest.raises(OmniError, match="parou de responder"):
        coord.run(tasks[:1], blobs, pool)
    assert "sem sinal de vida" in outcomes(coord)
