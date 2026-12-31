"""Instalação nova com vários clientes ao mesmo tempo: nenhum pode cair com "database is locked"."""

import os
import subprocess
import sys

import pytest

CODE = ("import time, sys\nfrom omnivision.store import db\n"
        "while time.time() < float(sys.argv[1]): pass\n"
        "with db() as con: con.execute('SELECT 1')\n")


@pytest.mark.parametrize("module", ["store", "core"])
def test_many_processes_open_a_brand_new_database(tmp_path, module):
    import time
    for round_ in range(5):
        env = os.environ | {"XDG_DATA_HOME": str(tmp_path / str(round_)), "XDG_CACHE_HOME": str(tmp_path / f"c{round_}")}
        go = str(time.time() + 1.5)
        procs = [subprocess.Popen([sys.executable, "-c", CODE.replace("store", module), go], env=env, stderr=subprocess.PIPE, text=True, encoding="utf-8") for _ in range(8)]
        errors = [p.communicate(timeout=60)[1].strip().splitlines()[-1:] for p in procs]
        assert [p.returncode for p in procs] == [0] * 8, errors
