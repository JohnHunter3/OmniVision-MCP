"""O fim de um trecho não pode incluir o comecinho da fala seguinte, depois de uma pausa longa."""

import subprocess

import pytest

from omnivision import director


@pytest.fixture
def talk(isolated, tmp_path):
    """Fala em 1,0–3,0 s, pausa de 0,8 s, próxima fala em 3,8–6,0 s."""
    path = tmp_path / "conversa.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "aevalsrc='0.4*sin(2*PI*220*t)*(between(t,1,3)+between(t,3.8,6))':s=16000:d=7", str(path)], check=True)
    return str(path)


@pytest.mark.parametrize("span,expected", [
    ((1.0, 3.9), (1.0, 3.0)),    # o transcritor avançou 0,1 s na fala seguinte
    ((2.9, 6.0), (3.8, 6.0)),    # começou 0,1 s antes do fim da anterior
    ((1.0, 6.0), (1.0, 6.0)),    # trecho que contém as duas falas inteiras fica como está
])
def test_a_sliver_of_the_neighbouring_line_is_dropped(talk, span, expected):
    (got,) = director._audible(talk, [span], keep_silent=True)
    assert got == pytest.approx(expected, abs=0.04)
