"""`omnivision demo`: cria um vídeo sintético, analisa e confere o resultado. Sem rede, sem GPU, sem modelos opcionais."""

from __future__ import annotations

import time

from .core import OmniError, config, run, tool

CARDS = (("0x111932", "FLIGHT 42", "white"), ("0x6BFFD6", "GATE 07", "0x111932"), ("0x33266F", "BOARDING", "white"))


def _clip() -> str:
    folder = config().exports_dir / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / "flight.mp4"
    if out.is_file():
        return str(out)
    inputs = []
    for color, text, ink in CARDS:
        inputs += ["-f", "lavfi", "-i", f"color=c={color}:s=640x360:r=24:d=2,drawtext=font='DejaVu Sans':text='{text}'"
                                        f":fontsize=78:fontcolor={ink}:x=(w-tw)/2:y=(h-th)/2"]
    partial = folder / "flight.partial.mp4"
    try:
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *inputs, "-filter_complex", "concat=n=3:v=1:a=0",
             "-c:v", "mpeg4", "-q:v", "2", "-pix_fmt", "yuv420p", str(partial)])
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
    return str(out)


def demo() -> dict:
    """Devolve o esperado e o obtido; `ok` só quando batem."""
    from . import media, ocr, video
    started = time.monotonic()
    clip = _clip()
    meta = media.get_metadata(clip)
    cuts = video.detect_scenes(clip)["cuts"]
    try:
        seen = [" ".join(i["text"] for i in ocr.extract_text(clip, t)["items"]) for t in (1.0, 3.0, 5.0)]
    except OmniError as exc:
        seen = [str(exc)]
    expected = [c[1] for c in CARDS]
    squash = lambda s: "".join(s.split()).upper()
    return {"video": clip, "duration_s": meta["duration_s"], "expected": {"cuts": 2, "texts": expected},
            "found": {"cuts": len(cuts), "cut_times_s": [c["time"] for c in cuts], "texts": seen},
            "ok": len(cuts) == 2 and [squash(x) for x in seen] == [squash(x) for x in expected],
            "seconds": round(time.monotonic() - started, 1),
            "next": f"omnivision analyze '{clip}'"}
