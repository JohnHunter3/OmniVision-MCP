import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(scope="session", autouse=True)
def isolated(tmp_path_factory):
    """Cache e exportações isolados; modelos reais são reaproveitados via link."""
    root = tmp_path_factory.mktemp("omni")
    real = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "omnivision/models"
    (root / "data/omnivision").mkdir(parents=True)
    if real.is_dir():
        (root / "data/omnivision/models").symlink_to(real)
    os.environ["XDG_CACHE_HOME"] = str(root / "cache")
    os.environ["XDG_DATA_HOME"] = str(root / "data")
    os.environ["XDG_CONFIG_HOME"] = str(root / "config")
    if os.environ.get("PYTEST_XDIST_WORKER"):  # vários processos: cada um usa menos CPU
        os.environ["OMNIVISION_THREADS"] = os.environ["OMP_NUM_THREADS"] = "2"
    os.environ["OMNIVISION_STUDIO_DIR"] = str(root / "studio")
    os.environ["OMNIVISION_ALLOWED_DIRS"] = str(tmp_path_factory.getbasetemp())
    from omnivision.core import reset_config
    reset_config()
    return root


@pytest.fixture(scope="session")
def media(tmp_path_factory, isolated):
    import synth
    return {k: str(v) for k, v in synth.build(tmp_path_factory.mktemp("mídia com espaços")).items()}
