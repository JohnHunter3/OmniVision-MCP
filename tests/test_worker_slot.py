"""Enquanto o executor limpa o cache ele já soltou a vaga: senão um job novo ficava na fila sem ninguém para pegar."""

import fcntl

from omnivision import jobs
from omnivision.core import config


def test_the_slot_is_free_while_the_cache_is_trimmed(isolated, monkeypatch):
    free = []

    def trim():
        with open(config().data_dir / "worker0.lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                free.append(True)
            except BlockingIOError:
                free.append(False)

    queue = [{"id": "job"}]
    monkeypatch.setattr(jobs, "trim_cache", trim)
    monkeypatch.setattr(jobs, "_claim", lambda: queue.pop() if queue else None)
    monkeypatch.setattr(jobs, "_execute", lambda r: None)
    assert jobs.work(idle=0.3) == 1 and free == [True]
