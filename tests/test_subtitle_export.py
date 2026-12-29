"""Exportar legendas: repetir não escreve, arquivo editado é preservado e chamadas simultâneas não se atropelam."""

import os
import threading
from pathlib import Path

import pytest

from omnivision import core, transcribe

FORMATS = ["srt", "vtt", "txt", "json"]
PAST = 1_000_000_000_000_000_000  # mtime fixado: qualquer escrita o muda


@pytest.fixture
def source(isolated, tmp_path, monkeypatch):
    calls = []

    def fake(*_a, **_k):  # como a real: a segunda vez vem do cache
        calls.append(1)
        return {"language": "pt", "cached": len(calls) > 1, "segments": [{"start": 0.0, "end": 1.0, "text": "olá", "words": []}]}

    monkeypatch.setattr(transcribe, "transcribe", fake)
    src = tmp_path / "fala.wav"
    src.write_bytes(b"RIFF-" + os.urandom(16))  # conteúdo único: pasta de exportação própria
    return str(src)


def export(source, fmt):
    return Path(transcribe.export_subtitles(source, fmt)["path"])


def listing(path):
    return sorted(p.name for p in path.parent.iterdir())


@pytest.mark.parametrize("fmt", FORMATS)
def test_repeating_an_export_does_not_write(source, fmt):
    first = export(source, fmt)
    content = first.read_bytes()
    os.utime(first, ns=(PAST, PAST))
    again = export(source, fmt)
    assert again == first and first.read_bytes() == content and first.stat().st_mtime_ns == PAST
    assert listing(first) == [first.name] and b'"cached"' not in content


@pytest.mark.parametrize("fmt", FORMATS)
def test_edited_files_are_kept_and_an_identical_variant_is_reused(source, fmt):
    first = export(source, fmt)
    original = first.read_bytes()
    first.write_bytes("edição minha".encode("latin-1"))
    second = export(source, fmt)
    assert second != first and second.read_bytes() == original and first.read_bytes() == "edição minha".encode("latin-1")
    os.utime(second, ns=(PAST, PAST))
    assert export(source, fmt) == second and second.stat().st_mtime_ns == PAST and len(listing(first)) == 2


@pytest.mark.parametrize("same", [True, False])
def test_two_simultaneous_exports_never_truncate(isolated, tmp_path, same):
    base = tmp_path / "x.srt"
    payloads = [b"a" * 200_000, b"a" * 200_000 if same else b"b" * 200_000]
    barrier, got = threading.Barrier(2), [None, None]

    def run(i):
        barrier.wait()
        got[i] = core.write_once(base, payloads[i])

    threads = [threading.Thread(target=run, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [p.read_bytes() for p in got] == payloads and (got[0] == got[1]) is same
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted({p.name for p in got})


@pytest.mark.parametrize("broken", ["write", "link"])
def test_a_failed_write_leaves_nothing_and_keeps_other_files(isolated, tmp_path, monkeypatch, broken):
    other = tmp_path / "x.srt"
    other.write_bytes(b"de outra chamada")

    def fail(*_a, **_k):
        raise OSError(28, "disco cheio")

    monkeypatch.setattr(core.os, "link" if broken == "link" else "fsync", fail)
    if broken == "link":  # sistema de arquivos sem hard link: cria direto, ainda sem sobrescrever
        assert core.write_once(other, b"novo").read_bytes() == b"novo"
    else:
        with pytest.raises(OSError):
            core.write_once(other, b"novo")
        assert [p.name for p in tmp_path.iterdir()] == ["x.srt"]
    assert other.read_bytes() == b"de outra chamada"
