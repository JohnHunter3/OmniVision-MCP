"""Métricas horizontais aproximadas do libass usando a fonte local."""

import functools
import subprocess

from PIL import ImageFont


@functools.lru_cache(maxsize=24)
def _face(family: str, bold: bool):
    pattern = family + (":weight=bold" if bold else ":weight=regular")
    try:
        path = subprocess.check_output(["fc-match", "-f", "%{file}", "--", pattern], timeout=2, stderr=subprocess.DEVNULL)
        return ImageFont.truetype(path.decode(), 256)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def line_width(lines: list[str], family: str, bold: bool, scale: float = 1.0) -> float:
    face = _face(family, bold)
    spans = []
    for line in lines:
        if face:
            # libass normaliza pela altura ascendente + descendente.
            spans.append(max(face.getlength(line), face.getbbox(line)[2]) / sum(face.getmetrics()))
        else:
            spans.append(sum(0.9 if c in "MWmw@" else 0.65 if c.isupper() else 0.56 for c in line))
    return max(1.0, max(spans, default=0.0) * scale * 1.04)
