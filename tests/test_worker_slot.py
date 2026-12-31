"""Enquanto o executor limpa o cache ele já soltou a vaga: senão um job novo ficava na fila sem ninguém para pegar."""

from omnivision import host, jobs
from omnivision.core import config


def test_the_slot_is_free_while_the_cache_is_trimmed(isolated, monkeypatch):
    free = []

    def trim():
        with open(config().data_dir / "worker0.lock", "a", encoding="utf-8") as lock:
            free.append(host.try_lock(lock))

    queue = [{"id": "job"}]
    monkeypatch.setattr(jobs, "trim_cache", trim)
    monkeypatch.setattr(jobs, "_claim", lambda: queue.pop() if queue else None)
    monkeypatch.setattr(jobs, "_execute", lambda r: None)
    assert jobs.work(idle=0.3) == 1 and free == [True]
