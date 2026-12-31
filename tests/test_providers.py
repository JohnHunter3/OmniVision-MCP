"""Contrato dos motores generativos: descoberta, seleção e execução com falhas injetadas."""

import sys
import threading
import time
from pathlib import Path

import pytest

from omnivision import models, ops, providers
from omnivision.core import Job, OmniError, config, current_job


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(config(), "min_free_disk_gb", 0.1)


def fake(monkeypatch, code: str):
    """Troca o processo do motor por um programa que falha de um jeito específico; recebe o caminho de saída."""
    monkeypatch.setattr(providers, "_command", lambda job: [
        sys.executable, "-c", "import json,sys,time\nout=json.load(open(sys.argv[1]))['out']\n" + code, str(job)])


def gen(**kw):
    return providers.generate_asset("Olá, teste.", provider="simulator", **kw)


def leftovers() -> list[Path]:
    d = config().exports_dir / "providers"
    return [p for p in d.iterdir() if p.name.startswith(".gen-")] if d.exists() else []


def test_discovery_declares_simulator_license_and_states():
    found = {g["name"]: g for g in ops.run("list_generators", {})["generators"]}
    assert found["simulator"]["simulator"] and not found["supertonic"]["simulator"]
    for g in found.values():
        assert g["modality"] == "narration" and g["license"] and g["requirements"]["network"] is False
        assert {"configured", "available", "tested"} <= set(g)


def test_missing_resource_is_explained_and_simulator_is_never_a_fallback(monkeypatch):
    monkeypatch.setattr(models, "path_of", lambda name: None)
    with pytest.raises(OmniError, match="tts-supertonic"):
        providers.generate_asset("Olá.")
    choice = providers.select_generator(provider="simulator")
    assert choice["simulator"] and "tts-supertonic" in choice["alternatives"][0]["why_not"]


def test_unknown_modality_provider_and_limits():
    for kw in ({"modality": "video"}, {"provider": "nuvem"}):
        with pytest.raises(OmniError):
            providers.select_generator(**kw)
    for text in ("", "a" * (providers.MAX_CHARS + 1)):
        with pytest.raises(OmniError, match="caracteres"):
            providers.generate_asset(text, provider="simulator")


def test_simulator_is_deterministic_recorded_and_never_overwrites():
    a, b = gen(), gen()
    assert a["path"] != b["path"] and Path(a["path"]).read_bytes() == Path(b["path"]).read_bytes()
    assert a["simulator"] and a["duration_s"] > 0 and not leftovers()
    tested = {g["name"]: g["tested"] for g in providers.list_generators()["generators"]}
    assert tested["simulator"]["audio_s"] == a["duration_s"]
    before = Path(a["path"]).read_bytes()
    with pytest.raises(OmniError, match="não será sobrescrito"):
        gen(output=a["path"])
    assert Path(a["path"]).read_bytes() == before


def test_output_outside_own_folders_is_refused(tmp_path):
    with pytest.raises(OmniError, match="fora das pastas"):
        gen(output=str(tmp_path / "x.wav"))


@pytest.mark.parametrize(("attr", "match"), [("disk", "disco insuficiente"), ("ram", "memória insuficiente")])
def test_low_resources(monkeypatch, attr, match):
    if attr == "disk":
        monkeypatch.setattr(config(), "min_free_disk_gb", 10**9)
    else:
        monkeypatch.setattr(providers.host, "ram_available_mb", lambda: 10)
    with pytest.raises(OmniError, match=match):
        gen()


OK = "print(json.dumps({'ok':True,'duration_s':1.0}))"
SILENT = "import numpy as np,soundfile as sf\nsf.write(out,np.zeros(16000),16000)\n"
TONE = "import numpy as np,soundfile as sf\nsf.write(out,0.1*np.ones(16000),16000)\n"


@pytest.mark.parametrize(("code", "match"), [
    ("print('nada de json')", "malformada"),
    ("", "malformada"),
    ("print(json.dumps({'ok':False,'duration_s':1}))", "malformada"),
    (OK, "não gerou saída"),
    ("open(out,'w').close()\n" + OK, "não gerou saída"),
    ("open(out,'wb').write(b'lixo'*100)\n" + OK, "corrompida"),
    (TONE + "d=open(out,'rb').read(); open(out,'wb').write(d[:len(d)//2])\n" + OK, "truncada"),
    (SILENT + OK, "muda"),
    (TONE + "print(json.dumps({'ok':True,'duration_s':9.0}))", "declarou"),
    (TONE + "sys.exit(3)", "código 3"),
])
def test_bad_engine_output_is_never_promoted(monkeypatch, code, match):
    fake(monkeypatch, code)
    out = config().exports_dir / "providers" / "ruim.wav"
    with pytest.raises(OmniError, match=match):
        gen(output=str(out))
    assert not out.exists() and not leftovers()


def test_timeout_and_cancel_kill_the_engine(monkeypatch):
    fake(monkeypatch, TONE + "time.sleep(60)")
    started = time.monotonic()
    with pytest.raises(OmniError, match="Timeout"):
        gen(timeout_s=1)
    job = Job()
    token = current_job.set(job)
    try:
        threading.Timer(0.5, job.cancel.set).start()
        with pytest.raises(OmniError, match="cancelado"):
            gen()
    finally:
        current_job.reset(token)
    assert time.monotonic() - started < 20 and not leftovers()
