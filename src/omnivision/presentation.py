"""Avisos de composição e ritmo. Nenhuma alteração automática na mídia."""

import numpy as np


def pause_plan(duration: float, silences: list[dict]) -> dict | None:
    """Propõe cortes em segundos da fonte, apenas no interior de pausas longas."""
    if duration <= 0:
        return None
    ranges = []
    for item in sorted(silences, key=lambda s: s["start"]):
        a, b = max(0.0, item["start"]), min(duration, item["end"])
        if b <= a:
            continue
        if ranges and a <= ranges[-1][1]:
            ranges[-1][1] = max(ranges[-1][1], b)
        else:
            ranges.append([a, b])
    long = [(a, b) for a, b in ranges if b - a > 1.5]
    quiet = sum(b - a for a, b in long)
    tail = bool(long and long[-1][1] >= duration - .08 and long[-1][1] - long[-1][0] >= 3)
    if quiet >= duration - .08 or (not tail and (quiet < 3 or quiet / duration < .2)):
        return None
    # Preserva a respiração na transição e um segundo para a leitura final.
    cuts = []
    for a, b in long:
        left = 0.0 if a < .08 else a + (1.0 if b >= duration - .08 else .30)
        right = duration if b >= duration - .08 else b - .22
        if right > left:
            cuts.append([round(left, 3), round(right, 3)])
    saved = sum(b - a for a, b in cuts)
    return {"long_pauses_s": round(quiet, 3), "share": round(quiet / duration, 4),
            "candidate_cuts_s": cuts, "saved_s": round(saved, 3), "preview_duration_s": round(duration - saved, 3)}


def black_margins(gray: np.ndarray) -> float:
    """Fração combinada de faixas horizontais pretas com centro visível."""
    h, w = gray.shape
    if h <= w or w < 8:
        return 0.0
    sample = gray[:, ::max(1, w // 100)]
    visible = np.flatnonzero((sample > 14).mean(axis=1) > .05)
    if len(visible) < h * .12:
        return 0.0
    top, bottom = int(visible[0]), h - int(visible[-1]) - 1
    if min(top, bottom) < .12 * h:
        return 0.0
    return (top + bottom) / h
