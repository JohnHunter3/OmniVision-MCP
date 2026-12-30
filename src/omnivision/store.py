"""Banco persistente (memória, estilos, acervo, tarefas, experiência). Separado do cache descartável."""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from .core import OmniError, config, file_lock

# Cada item é uma migração; nunca editar uma já publicada, só acrescentar.
MIGRATIONS = [
    """
    CREATE TABLE memory(
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT 'global', project TEXT, source TEXT, evidence TEXT,
        confidence REAL NOT NULL DEFAULT 0.5, version INT NOT NULL DEFAULT 1,
        created REAL NOT NULL, updated REAL NOT NULL);
    CREATE INDEX memory_lookup ON memory(kind, key, scope);
    CREATE TABLE memory_history(
        memory_id TEXT, version INT, value TEXT, confidence REAL, reason TEXT, at REAL);
    CREATE TABLE styles(
        name TEXT PRIMARY KEY, data TEXT NOT NULL, version INT NOT NULL DEFAULT 1,
        created REAL NOT NULL, updated REAL NOT NULL);
    CREATE TABLE style_history(name TEXT, version INT, data TEXT, at REAL);
    CREATE TABLE assets(
        path TEXT PRIMARY KEY, sha TEXT, kind TEXT, size INT, mtime INT, info TEXT, tags TEXT,
        vector BLOB, indexed REAL);
    CREATE INDEX assets_sha ON assets(sha);
    CREATE VIRTUAL TABLE assets_fts USING fts5(
        path UNINDEXED, name, tags, content, tokenize='unicode61 remove_diacritics 2');
    CREATE TABLE jobs(
        id TEXT PRIMARY KEY, operation TEXT NOT NULL, params TEXT NOT NULL, status TEXT NOT NULL,
        priority INT NOT NULL DEFAULT 5, progress REAL NOT NULL DEFAULT 0, step TEXT, result TEXT,
        error TEXT, pid INT, cancel INT NOT NULL DEFAULT 0, attempts INT NOT NULL DEFAULT 0,
        depends TEXT NOT NULL DEFAULT '[]', state TEXT NOT NULL DEFAULT '{}',
        created REAL NOT NULL, started REAL, updated REAL NOT NULL);
    CREATE TABLE runs(
        id INTEGER PRIMARY KEY, operation TEXT, strategy TEXT, context TEXT, seconds REAL,
        peak_mb REAL, ok INT, error TEXT, score REAL, at REAL);
    CREATE INDEX runs_lookup ON runs(operation, strategy);
    """,
]


def path() -> Path:
    return config().data_dir / "studio.db"


def _migrate(con: sqlite3.Connection) -> None:
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version == len(MIGRATIONS):
        return
    if version > len(MIGRATIONS):
        raise OmniError("O banco foi criado por uma versão mais nova do OmniVision. Atualize o programa.")
    if version:  # cópia de segurança antes de alterar dados existentes
        target = sqlite3.connect(path().with_suffix(f".v{version}.bak"))
        with target:
            con.backup(target)
        target.close()
    con.execute("BEGIN IMMEDIATE")
    version = con.execute("PRAGMA user_version").fetchone()[0]  # outro processo pode ter migrado
    try:
        for i, script in enumerate(MIGRATIONS[version:], version + 1):
            for statement in filter(str.strip, script.split(";")):
                con.execute(statement)
            con.execute(f"PRAGMA user_version={i}")
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


@contextlib.contextmanager
def db():
    con = sqlite3.connect(path(), timeout=30, isolation_level=None)
    try:
        con.row_factory = sqlite3.Row
        # trocar para WAL e migrar não respeitam o timeout do SQLite: dois processos num banco novo davam "locked"
        with file_lock(path().with_name("studio.db.setup.lock")):
            con.execute("PRAGMA journal_mode=WAL")
            _migrate(con)
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def backup(label: str = "") -> dict:
    """Copia banco e configuração. Projetos ficam na pasta do estúdio, com versões próprias."""
    if not re.fullmatch(r"[\w-]{0,40}", label):  # o rótulo vira nome de pasta: sem isto, "../" grava fora de data_dir
        raise OmniError("label aceita só letras, números, '_' e '-', até 40 caracteres")
    cfg = config()
    target = cfg.data_dir / "backups" / (time.strftime("%Y%m%d-%H%M%S") + (f"-{label}" if label else ""))
    base, n = target, 2
    while target.exists():  # dois backups no mesmo segundo
        target, n = base.with_name(f"{base.name}-{n}"), n + 1
    target.mkdir(parents=True, mode=0o700)
    with db() as con:
        con.execute("COMMIT")
        out = sqlite3.connect(target / "studio.db")
        with out:
            con.backup(out)
        out.close()
        con.execute("BEGIN")
    import os
    conf = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "omnivision/config.toml"
    if conf.is_file():
        shutil.copy2(conf, target)
    return {"path": str(target), "files": sorted(f.name for f in target.iterdir())}


def list_backups() -> list[str]:
    root = config().data_dir / "backups"
    return sorted((d.name for d in root.glob("*") if (d / "studio.db").is_file()), reverse=True)


def restore(name: str) -> dict:
    """Restaura o banco. O estado atual é copiado antes, então a restauração é reversível."""
    source = (config().data_dir / "backups" / name).resolve()
    if source.parent != (config().data_dir / "backups").resolve() or not (source / "studio.db").is_file():
        raise OmniError(f"Backup não encontrado: {name}. Disponíveis: {', '.join(list_backups()) or 'nenhum'}")
    current = backup("antes-de-restaurar")
    src = sqlite3.connect(source / "studio.db")
    if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        src.close()
        raise OmniError("Backup corrompido; nada foi alterado.")
    dst = sqlite3.connect(path(), timeout=30)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    with db():  # aplica migrações se o backup for antigo
        pass
    return {"restored": name, "previous_state": current["path"]}
