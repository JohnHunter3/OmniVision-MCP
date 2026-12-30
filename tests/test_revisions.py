"""Uma edição feita sobre uma versão antiga não passa por cima da mais nova, venha do painel, do MCP ou da CLI."""

import pytest

from omnivision import ops, projects
from omnivision.core import OmniError


def test_stale_edit_is_refused_under_the_project_lock(isolated, tmp_path):
    pid = projects.create_project(f"revisão {tmp_path.name}")["project"]
    tl = {"width": 320, "height": 180, "video": [{"src": "color:#305070", "duration": 1}]}
    first = projects.save_timeline(pid, tl)["version"]
    projects.save_timeline(pid, tl, "outro cliente", base_version=first)
    with pytest.raises(OmniError, match="nada foi gravado"):
        ops.run("save_timeline", {"project": pid, "tl": tl, "base_version": first})
    assert projects.manifest(pid)["timeline_version"] == first + 1
    assert projects.save_timeline(pid, tl)["version"] == first + 2  # sem base_version continua como antes
