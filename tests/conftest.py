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
    # cada processo de teste compila o numba na sua pasta (persistente, para não recompilar a cada execução)
    os.environ["NUMBA_CACHE_DIR"] = str(Path(__file__).parent.parent / ".pytest_cache/numba" / os.environ.get("PYTEST_XDIST_WORKER", "main"))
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


# Quem instala sem modelos (--no-models) precisa poder atualizar: esses testes são pulados, não reprovados.
NEEDS = {"test_transcription_and_subtitles": ["whisper"], "test_speech_detection_and_tags": ["silero-vad", "audio-tagger"],
         "test_speakers": ["diar-segmentation", "diar-embedding"], "test_silence_not_transcribed": ["whisper", "silero-vad"], "test_objects_runs": ["yolox-s"],
         "test_reframe_follows_the_subject": ["segment-u2netp"],
         "test_gpu_failure_falls_back_to_cpu": ["whisper"], "test_edit_exports": ["whisper"],
         "test_full_analysis_timeline_search_cache": ["whisper", "yolox-s", "audio-tagger"],
         "test_protocol_tools_images_errors": ["whisper", "yolox-s", "audio-tagger"], "test_two_clients_in_parallel": ["whisper", "yolox-s", "audio-tagger"]}


def pytest_collection_modifyitems(items):
    from omnivision.models import find_whisper_model, path_of
    have = lambda n: bool(find_whisper_model() if n == "whisper" else path_of(n))
    for item in items:
        if missing := [n for n in NEEDS.get(item.originalname, []) if not have(n)]:
            item.add_marker(pytest.mark.skip(reason=f"modelo ausente: {', '.join(missing)}"))
