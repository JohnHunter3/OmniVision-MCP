"""PORT-MUSIC-01: diagnóstico por operação e uso sem o ambiente do mantenedor. Nada aqui precisa de SONORA nem de REAPER."""

import shutil
import json
from pathlib import Path

import pytest

from omnivision import capabilities, host, music_studio as ms, ops
from omnivision.core import OmniError, config

PORTABLE = ["list_genres", "genre_profile", "generate_midi"]
VALID = '{"ok": {"with_recipe": {"x": {"bpm": 90, "mode": "menor", "roles": ["pad"]}}, "profiles_only": []}}'


@pytest.fixture
def studio(tmp_path, monkeypatch):
    if host.WINDOWS:
        pytest.skip("o lançador do SONORA é um script de shell: a integração é só para Linux e macOS")
    """Estúdios vazios, em caminho com espaço e acento; REAPER 'presente'. Devolve um criador de lançador falso do SONORA."""
    sonora, production = tmp_path / "Meu SONÓRA", tmp_path / "Produção"
    cfg = config()
    monkeypatch.setattr(cfg, "sonora_dir", sonora)
    monkeypatch.setattr(cfg, "music_studio_dir", production)
    real = capabilities.program
    monkeypatch.setattr(capabilities, "program", lambda n: "/usr/bin/reaper" if n == "reaper" else real(n))

    def launcher(script: str, executable: bool = True):
        sonora.mkdir(exist_ok=True)
        f = sonora / "sonora"
        f.write_text("#!/bin/sh\n" + script, encoding="utf-8")
        f.chmod(0o755 if executable else 0o644)
        return f

    capabilities._file().unlink(missing_ok=True)
    yield launcher
    capabilities._file().unlink(missing_ok=True)


def state(value):
    return value if isinstance(value, str) else value["status"]


def test_fake_studio_file_does_not_make_creation_available(studio):
    (config().music_studio_dir / "_tools").mkdir(parents=True)
    (config().music_studio_dir / "_tools/studio.py").write_text("", encoding="utf-8")
    caps = capabilities.get_capabilities()["capabilities"]
    assert state(caps["creation"]["music"]) == "partial" and "SONORA" in caps["creation"]["music"]["reason"]
    assert state(caps["analysis"]["music"]) != "unavailable"


def test_stale_proof_never_certifies_and_reaper_never_downgrades_analysis(studio):
    analysis = capabilities.get_capabilities()["capabilities"]["analysis"]["music"]
    for ok in (True, False):  # formato antigo, sem a assinatura do ambiente
        capabilities._file().write_text(json.dumps({"reaper": {"ok": ok, "detail": "velho", "at": "2026-01-01 00:00"}}), encoding="utf-8")
        caps = capabilities.get_capabilities()["capabilities"]
        assert state(caps["creation"]["music"]) == "partial" and caps["analysis"]["music"] == analysis
    capabilities._file().write_text("{corrompido", encoding="utf-8")
    assert capabilities.get_capabilities()["capabilities"]


def test_launcher_without_permission_is_not_available(studio):
    studio("exit 0\n", executable=False)
    assert not ms.available()
    detail = capabilities.get_capabilities(details=True)["operations"]["search_instruments"]
    assert detail["status"] == "unavailable" and "permissão" in detail["fix"]
    with pytest.raises(OmniError, match="permissão"):
        ops.run("search_instruments", {"query": "piano"})


def test_requested_test_that_cannot_run_says_why(studio):
    r = capabilities.run_diagnostics(["reaper"])
    assert not r["ok"] and not r["results"] and "SONORA" in r["skipped"]["reaper"]


@pytest.mark.parametrize("script", ["exit 3\n", "printf 'nada' > \"$4\"\n", "echo 'segredo /home/alguem/x' >&2; exit 1\n"])
def test_broken_bridge_is_reported_without_leaking(studio, script):
    studio(script)
    with pytest.raises(OmniError) as err:
        ms.search_instruments("piano")
    assert "segredo" not in str(err.value) and str(Path.home()) not in str(err.value)
    r = capabilities.run_diagnostics(["sonora"])
    assert not r["ok"] and not r["results"]["sonora"]["ok"]
    creation = capabilities.get_capabilities()["capabilities"]["creation"]["music"]
    assert state(creation) == "partial"
    # o que não depende do estúdio continua: cai para o compositor próprio e avisa
    out = ms.generate_midi("lo-fi", bars=4)
    assert out["engine"] == "omnivision" and out["warning"] and Path(out["midi"]).read_bytes()[:4] == b"MThd"


def test_hung_bridge_is_stopped(studio, monkeypatch):
    studio("sleep 30\n")
    with pytest.raises(OmniError, match="Timeout|tempo"):
        ms._ask("search", 1, query="x")


def test_every_music_operation_declares_requirements(studio):
    assert set(ops.REGISTRY["music"]) == set(ms.NEEDS)
    detail = capabilities.get_capabilities(details=True)["operations"]
    assert set(detail) == set(ms.NEEDS)
    for name, info in detail.items():
        if info["status"] == "unavailable":
            assert info["missing"] and info["fix"], name
    assert all(detail[n]["status"] == "available" for n in PORTABLE + ["analyze_music", "export_reaper"])
    assert detail["create_music_project"]["missing"] == ["sonora"]


def test_queueing_an_impossible_operation_fails_like_running_it(studio):
    from omnivision import jobs
    errors = []
    for call in (lambda: ops.run("create_music_project", {"genre": "pop"}), lambda: jobs.submit("create_music_project", {"genre": "pop"}, start=False)):
        with pytest.raises(OmniError) as e:
            call()
        errors.append(str(e.value))
    assert errors[0] == errors[1] and "SONORA" in errors[0]
    assert "indisponível" in ops.describe("music")["create_music_project"]


def test_setup_reports_and_never_downloads_without_consent(studio, monkeypatch, capsys):
    from omnivision import cli, models
    monkeypatch.setattr(models, "status", lambda: [{"name": "yolox-s", "installed": False, "size_mb": 36, "license": "Apache-2.0", "use": "x", "group": "core", "path": ""}])
    fetched = []
    monkeypatch.setattr(models, "install", lambda name, *_: fetched.append(name))
    assert cli.main(["setup"]) == 0 and not fetched  # sem terminal interativo não há consentimento
    text = capsys.readouterr().out
    assert "OmniVision Unified" in text and "Criação musical via SONORA/REAPER: executável do SONORA não encontrado" in text and "36 MB" in text
    monkeypatch.setattr(config(), "min_free_disk_gb", 1e9)
    assert cli.main(["setup", "--yes"]) == 1 and not fetched and "Espaço insuficiente" in capsys.readouterr().out
    monkeypatch.setattr(config(), "min_free_disk_gb", 0)
    assert cli.main(["setup", "--yes"]) == 0 and fetched == ["yolox-s"]


def test_portable_genres_and_midi_without_any_studio(studio):
    listed = ms.list_genres()
    assert len(listed["with_recipe"]) == 18 and listed["engine"] == "omnivision" and listed["note"]
    profile = ms.genre_profile("techno")
    assert profile["recipe"]["bpm"] == 132 and "profile" not in profile and profile["note"]
    a, b, c = (ms.generate_midi("house", bars=8, seed=s) for s in (4, 4, 5))
    data = [Path(x["midi"]).read_bytes() for x in (a, b, c)]
    assert data[0] == data[1] != data[2] and sum(a["tracks"].values()) == a["notes"] > 60
    mido = pytest.importorskip("mido")
    midi = mido.MidiFile(a["midi"])
    assert round(mido.tempo2bpm(next(m.tempo for m in midi.tracks[0] if m.type == "set_tempo"))) == a["bpm"]
    assert sum(1 for t in midi.tracks for m in t if m.type == "note_on") == a["notes"]
    for bad in ({"genre": "genero que nao existe"}, {"genre": "pop", "progression": "Zm7"}):
        with pytest.raises(OmniError):
            ms.generate_midi(**bad)


def test_the_client_receives_the_reason_of_a_failure(isolated, monkeypatch, tmp_path):
    import anyio
    from test_mcp import _session

    monkeypatch.setenv("OMNIVISION_SONORA_DIR", str(tmp_path / "sem estudio"))

    async def run(s, _init):
        out = []
        for name, args in (("run_operation", {"operation": "create_music_project", "params": {"genre": "pop"}}),
                           ("run_operation", {"operation": "create_music_project", "params": {"genre": "pop"}, "background": True}),
                           ("get_metadata", {"path": "/etc/passwd"})):
            r = await s.call_tool(name, args)
            out.append((r.is_error, r.content[0].text))
        return out

    now, queued, denied = anyio.run(_session, run)
    assert now[0] and "executável do SONORA não encontrado" in now[1] and now[1] == queued[1]
    assert denied[0] and len(denied[1]) > len("Error executing tool get_metadata: ")


def test_a_passed_test_certifies_only_what_it_ran(studio):
    studio("printf '%s' '" + VALID + "' > \"$4\"\n")
    assert capabilities.run_diagnostics(["sonora"])["ok"]
    detail = capabilities.get_capabilities(details=True)["operations"]
    assert detail["list_genres"]["status"] == "working"
    assert detail["search_instruments"]["status"] == detail["mix_music"]["status"] == "available"
    assert state(capabilities.get_capabilities()["capabilities"]["creation"]["music"]) == "available"


def test_every_short_length_composes(studio):
    for bars in [*range(4, 34), 255, 256]:
        assert ms.generate_midi("pop", bars=bars)["bars"] == bars
    with pytest.raises(OmniError, match="vazia"):
        ms.generate_midi("pop", progression="|")


def test_a_hung_studio_still_lets_portable_functions_answer(studio, monkeypatch):
    studio("sleep 30\n")
    real = ms.run
    monkeypatch.setattr(ms, "run", lambda cmd, timeout, **kw: real(cmd, timeout=1, **kw))
    out = ms.generate_midi("lo-fi", bars=4)
    assert out["engine"] == "omnivision" and out["warning"]


@pytest.mark.parametrize("body", ['{"ok":{}}', '{"ok":null}', '["ok"]', '{"ok":{"with_recipe":{}}}'])
def test_invalid_genres_cannot_certify_sonora(studio, body):
    studio("printf '%s' '" + body + "' > \"$4\"\n")
    report = capabilities.run_diagnostics(["sonora"])
    assert not report["ok"]
    result = ms.list_genres()
    assert result["engine"] == "omnivision" and result["with_recipe"]
    assert result.get("warning")
    detail = capabilities.get_capabilities(details=True)["operations"]
    assert detail["list_genres"]["status"] != "working"


def test_no_ffmpeg_in_summary_and_execution(studio, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(host, "find_program", shutil.which)  # nem nas pastas padrão do instalador
    caps = capabilities.get_capabilities(details=True)
    info = caps["operations"]["analyze_music"]
    assert info["status"] == "unavailable" and "ffmpeg" in info["missing"]
    assert state(caps["capabilities"]["analysis"]["music"]) in {"partial", "unavailable"}
    with pytest.raises(OmniError) as caught:
        ms.require("analyze_music")
    assert "análise, gêneros e midi continuam funcionando" not in str(caught.value).lower()


def answer(body: str, code: int = 0) -> str:
    return "printf '%s' '" + body + "' > \"$4\"\nexit " + str(code) + "\n"


@pytest.mark.parametrize("script", [answer('{"ok": {"results": []}, "error": "ValueError: x"}'), answer('{"ok": {"results": []}}', 2),
                                    answer("{}"), answer('{"ok": []}')])
def test_ambiguous_envelope_or_failed_process_is_never_success(studio, script):
    studio(script)
    with pytest.raises(ms.StudioError):
        ms.search_instruments("piano")


def test_refusals_are_kept_and_technical_details_hidden(studio):
    studio(answer('{"error": "ValueError: instrumento fora do catálogo: z (ver /home/alguem/x.db)"}'))
    with pytest.raises(OmniError, match="fora do catálogo") as err:
        ms.search_instruments("z")
    assert not isinstance(err.value, ms.StudioError) and "/home/alguem" not in str(err.value)
    studio(answer('{"error": "ModuleNotFoundError: No module named segredo"}'))
    with pytest.raises(ms.StudioError) as err:
        ms.search_instruments("z")
    assert "segredo" not in str(err.value) and not err.value.bridge
    assert ms.list_genres()["engine"] == "omnivision"  # portátil: continua, dizendo de onde veio


def test_a_promised_file_that_does_not_exist_is_a_failure(studio, tmp_path):
    ghost = tmp_path / "nao_existe.rpp"
    studio(answer('{"ok": {"project": "%s", "roles": {"Piano": "harmonia"}}}' % ghost))
    with pytest.raises(ms.StudioError, match="inválido ou sem o arquivo"):
        ms.create_music_project("pop", mix=False, master=False)
    studio(answer('{"ok": {"midi": "%s", "notes": 3, "tracks": {"a": 3}}}' % ghost))
    out = ms.generate_midi("pop", bars=8)
    assert out["engine"] == "omnivision" and Path(out["midi"]).is_file() and out["midi"] != str(ghost)


def test_broken_bridge_and_broken_catalogue_are_different(studio):
    studio("exit 3\n")
    assert not capabilities.run_diagnostics(["sonora"])["ok"]
    detail = capabilities.get_capabilities(details=True)["operations"]
    assert detail["create_music_project"]["status"] == detail["search_instruments"]["status"] == "failed"
    assert detail["list_genres"]["status"] == detail["generate_midi"]["status"] == "available"
    studio(answer('{"ok": {"with_recipe": {}, "profiles_only": []}}'))
    capabilities.run_diagnostics(["sonora"])
    detail = capabilities.get_capabilities(details=True)["operations"]
    assert detail["create_music_project"]["status"] == detail["search_instruments"]["status"] == "available"
    assert detail["list_genres"]["status"] != "working" and detail["list_genres"]["note"]


def test_proof_expires_with_permission_and_launcher_loss(studio):
    exe = studio(answer(VALID))
    assert capabilities.run_diagnostics(["sonora"])["ok"]
    assert capabilities.get_capabilities(details=True)["operations"]["list_genres"]["status"] == "working"
    exe.chmod(0o700)
    assert capabilities.get_capabilities(details=True)["operations"]["list_genres"]["status"] == "available"
    ms.require("search_instruments")
    exe.unlink()  # sumiu entre o diagnóstico e o uso
    with pytest.raises(OmniError, match="não encontrado"):
        ms._ask("search", query="x")


def test_without_ffprobe_analysis_is_not_announced(studio, monkeypatch):
    real = host.find_program
    monkeypatch.setattr(host, "find_program", lambda n: None if n == "ffprobe" else real(n))
    detail = capabilities.get_capabilities(details=True)["operations"]
    assert detail["analyze_music"]["missing"] == ["ffprobe"]
    with pytest.raises(OmniError) as err:
        ops.run("analyze_music", {"path": "x.wav"})
    assert "análise musical" not in str(err.value).split("Continuam disponíveis")[-1]


def test_sonora_without_its_fixed_studio_is_unavailable(studio, monkeypatch, tmp_path):
    studio("exit 0\n")
    (config().sonora_dir / "core/sonora").mkdir(parents=True)
    (config().sonora_dir / "core/sonora/reaper.py").write_text("", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path / "casa vazia"))
    detail = capabilities.get_capabilities(details=True)["operations"]
    assert detail["search_instruments"]["status"] == "unavailable" and "Production" in detail["search_instruments"]["fix"]
    assert ms.list_genres()["engine"] == "omnivision"
