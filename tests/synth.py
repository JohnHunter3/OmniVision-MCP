"""Gera mídia sintética com verdade conhecida (tempos, textos, BPM, tom)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from omnivision import host

FONT = host.font_file("DejaVu Sans", 700).replace("\\", "/").replace(":", r"\\:")  # escapado para o filtro drawtext
SPEECH = "Olá! Hoje a promoção é especial. Aproveite e garanta o seu desconto agora."
SR = 22050


def ff(*args) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True)


def song(path: Path, seconds: float = 16.0, bpm: float = 120.0) -> None:
    """Progressão C - G - Am - F, um acorde por compasso 4/4, com bumbo e caixa."""
    chords = [(261.63, 329.63, 392.0), (196.0, 246.94, 293.66), (220.0, 261.63, 329.63),
              (174.61, 220.0, 261.63)]
    beat = 60 / bpm
    t = np.arange(int(seconds * SR)) / SR
    y = np.zeros_like(t)
    rng = np.random.default_rng(1)
    for k in range(int(seconds / beat)):
        a, b = int(k * beat * SR), int((k + 1) * beat * SR)
        seg = t[a:b] - t[a]
        for f in chords[(k // 4) % 4]:
            y[a:b] += 0.12 * np.sin(2 * np.pi * f * seg) * np.exp(-seg * 1.5)
        n = min(int(0.09 * SR), b - a)
        env = np.exp(-np.arange(n) / (0.02 * SR))
        if k % 2 == 0:
            y[a:a + n] += 0.6 * np.sin(2 * np.pi * 60 * np.arange(n) / SR) * env
        else:
            y[a:a + n] += 0.3 * rng.standard_normal(n) * env
    y *= 0.8 / np.abs(y).max()
    sf.write(path, np.stack([y, y * 0.9], axis=1), SR)


def speech(path: Path, text: str = SPEECH) -> None:
    # pela saída padrão: no Windows o espeak-ng não grava em pasta com acento
    r = subprocess.run([host.find_program("espeak-ng") or "espeak-ng", "-v", "pt-br", "-s", "145", "--stdout", text], check=True, capture_output=True)
    path.write_bytes(r.stdout)


def scene(path: Path, color: str, text: str, size: str, dur: float, extra: str = "") -> None:
    w, h = map(int, size.split("x"))
    safe = text.replace(":", r"\:")
    draw = (f"drawtext=expansion=none:fontfile={FONT}:text='{safe}':fontsize={min(w, h) // 14}:fontcolor=white:"
            f"borderw=4:bordercolor=black:x=(w-tw)/2:y=h*0.42")
    ff("-f", "lavfi", "-i", f"color=c={color}:s={size}:r=30:d={dur}", "-vf",
       (extra + "," if extra else "") + draw, "-c:v", "libx264", "-preset", "veryfast",
       "-pix_fmt", "yuv420p", path)


def concat(parts: list[Path], out: Path, audio: Path | None = None) -> None:
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    args = ["-f", "concat", "-safe", "0", "-i", lst]
    if audio:
        args += ["-i", audio, "-c:a", "aac", "-b:a", "128k", "-shortest"]
    ff(*args, "-c:v", "copy", out)
    lst.unlink()


def build(root: Path) -> dict[str, Path]:
    root.mkdir(parents=True, exist_ok=True)
    m: dict[str, Path] = {}
    music = root / "música teste (120 bpm).wav"
    song(music)
    m["music"] = music

    # vertical: 3 cenas de 3 s (cortes em 3 e 6), fala em PT sobre elas
    colors = [("0x204080", "OFERTA R$ 499,90"), ("0x803020", "SÓ HOJE 50% OFF"),
              ("0x206030", "COMPRE AGORA")]
    parts = []
    for i, (c, text) in enumerate(colors):
        parts.append(root / f"v{i}.mp4")
        scene(parts[-1], c, text, "1080x1920", 3.0, f"drawbox=x=100+{i}*250:y=300+{i}*380:w=380:h=380:"
              "color=white@0.6:t=fill")
    voice = root / "voz.wav"
    speech(voice)
    padded = root / "voz9.wav"
    ff("-i", voice, "-af", "apad", "-t", "9", padded)
    m["voice"] = voice
    m["vertical"] = root / "vídeo vertical com ação.mp4"
    concat(parts, m["vertical"], padded)

    m["horizontal"] = root / "horizontal.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=4", "-i", music, "-shortest", "-c:v",
       "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", m["horizontal"])

    m["noaudio"] = root / "sem_audio.mp4"
    ff("-f", "lavfi", "-i", "testsrc=s=640x360:r=25:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
       m["noaudio"])

    m["silence"] = root / "silencio.mp4"
    ff("-f", "lavfi", "-i", "color=c=gray:s=640x360:r=25:d=4", "-f", "lavfi", "-i",
       "anullsrc=r=44100:cl=stereo", "-t", "4", "-c:v", "libx264", "-c:a", "aac", m["silence"])

    # preto com fade: preto 0-1, fade in 1-2
    m["fade"] = root / "fade.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=5", "-vf", "fade=t=in:st=1:d=1,fade=t=out:st=3:d=1",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", m["fade"])

    # VFR: 2 s a 30 fps seguidos de 2 s a 10 fps
    m["vfr"] = root / "vfr.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4", "-vf", "select='lt(t,2)+not(mod(n,3))'",
       "-fps_mode", "vfr", "-c:v", "libx264", "-pix_fmt", "yuv420p", m["vfr"])

    m["rotated"] = root / "rotacionado.mp4"
    ff("-display_rotation", "90", "-i", m["noaudio"], "-c", "copy", m["rotated"])

    m["corrupt"] = root / "corrompido.mp4"
    m["corrupt"].write_bytes(m["horizontal"].read_bytes()[: 6000])
    m["garbage"] = root / "lixo.mp4"
    m["garbage"].write_bytes(np.random.default_rng(0).bytes(40000))

    m["duplicate"] = root / "cópia duplicada.mp4"
    shutil.copy(m["vertical"], m["duplicate"])
    m["image"] = root / "arte.png"
    ff("-ss", "1", "-i", m["vertical"], "-frames:v", "1", m["image"])
    for p in parts + [padded]:
        p.unlink()
    return m
