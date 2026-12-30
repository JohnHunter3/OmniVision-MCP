"""O mesmo pedido de narração dá o mesmo áudio: o motor sorteia ruído se não receber semente."""

from pathlib import Path

import pytest

from omnivision import voice
from omnivision.models import path_of


@pytest.mark.skipif(path_of("tts-supertonic") is None, reason="voz não instalada")
def test_same_request_gives_the_same_audio(isolated):
    takes = []
    for _ in range(2):
        path = Path(voice.narrate("A biblioteca abre de segunda a sexta.", voice="M2")["path"])
        takes.append(path.read_bytes())
        path.unlink()
    assert takes[0] == takes[1]
