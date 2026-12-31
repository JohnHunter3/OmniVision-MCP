"""Controles defensivos: rede local, gravação atômica, cache limitado, legendas sem sobrescrita, checksums."""

import os

import pytest

from omnivision import core, models, transcribe, vision


@pytest.mark.parametrize("url,ok", [
    ("http://127.0.0.1:11434", True), ("http://localhost:11434", True), ("http://[::1]:11434", True),
    ("http://127.0.0.1.example.com", False), ("http://localhost@example.com", False),
    ("http://localhost.example.com", False), ("file:///etc/passwd", False),
])
def test_ollama_must_be_really_local(url, ok):
    assert vision._is_local(url) is ok


def test_write_atomic_leaves_no_temporary_file_on_failure(tmp_path, monkeypatch):
    target = tmp_path / "x.json"
    target.write_text("antes", encoding="utf-8")

    def boom(*_):
        raise OSError("disco cheio")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        core.write_atomic(target, "depois")
    assert target.read_text(encoding="utf-8") == "antes" and list(tmp_path.iterdir()) == [target]


def test_cache_is_trimmed_to_the_limit(isolated, monkeypatch):
    old = core.work_dir("f" * 32)
    (old / "blob").write_bytes(b"0" * 4096)
    monkeypatch.setattr(core.config(), "cache_limit_gb", 0.0)
    core.trim_cache()
    assert not old.exists()


def test_subtitle_export_never_overwrites_an_edited_file(isolated, tmp_path, monkeypatch):
    src = tmp_path / "fala.wav"
    src.write_bytes(b"RIFF-teste")
    monkeypatch.setattr(transcribe, "transcribe", lambda *a, **k: {
        "language": "pt", "segments": [{"start": 0.0, "end": 1.0, "text": "olá", "words": []}]})
    first = transcribe.export_subtitles(str(src), "srt")["path"]
    assert transcribe.export_subtitles(str(src), "srt")["path"] == first
    with open(first, "a", encoding="utf-8") as fh:
        fh.write("revisado\n")
    second = transcribe.export_subtitles(str(src), "srt")["path"]
    assert second != first and "revisado" in open(first, encoding="utf-8").read()
    with open(second, "wb") as fh:  # salvo por um editor em Latin-1
        fh.write("edição".encode("latin-1"))
    assert transcribe.export_subtitles(str(src), "srt")["path"] not in (first, second)


def test_separation_never_downloads_weights(monkeypatch, tmp_path):
    from omnivision import audio
    monkeypatch.setenv("TORCH_HOME", str(tmp_path))
    assert not audio.demucs_weights()
    (tmp_path / "hub/checkpoints").mkdir(parents=True)
    (tmp_path / "hub/checkpoints/955717e8-x.th").write_bytes(b"0")
    assert audio.demucs_weights()


def test_release_models_have_pinned_checksums():
    assert set(models.SHA256) <= set(models.CATALOG)
    assert all(len(h) == 64 and int(h, 16) >= 0 for h in models.SHA256.values())
    assert set(models.CATALOG) - set(models.SHA256) <= {"whisper-small"}


@pytest.mark.parametrize("label", ["/../../ESCAPED", "../x", "a/b", "x" * 41])
def test_backup_label_cannot_leave_the_data_folder(isolated, label):
    from omnivision import store
    from omnivision.core import OmniError
    with pytest.raises(OmniError):
        store.backup(label)
    assert store.backup("antes-do-teste_1")["files"]
