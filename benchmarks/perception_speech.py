#!/usr/bin/env python3
"""pt-BR transcription against a known script, with the local synthetic voice.

    python benchmarks/perception_speech.py [--language pt] [--out results.json]

A synthetic voice checks plumbing, numbers, noise and silence handling. It does NOT measure accuracy on human speech or
Brazilian accents: that needs consented recordings. WER and CER ignore case and punctuation and are computed on the phrases
without figures; phrases with figures are scored by whether every number comes out right.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

PLAIN = [
    "Hoje vamos aprender a organizar as contas da casa sem complicação.",
    "Primeiro anote tudo o que entra e tudo o que sai durante o mês.",
    "Depois separe um valor para as despesas que não podem atrasar.",
    "Se sobrar dinheiro, guarde uma parte antes de gastar o resto.",
    "Não confie só na memória, porque os pequenos gastos somem.",
]
NUMBERS = [
    ("A parcela fica em R$ 337,30 por mês.", ["337,30"]),
    ("O preço à vista é R$ 1.299,90.", ["1299,90"]),
    ("A taxa é de 17% ao longo do contrato.", ["17"]),
    ("A reunião começa às 14h30 do dia 25.", ["14", "30", "25"]),
    ("O carro custa 45 mil reais.", ["45"]),
]


def norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def errors(ref: list, hyp: list) -> int:
    row = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, h in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (r != h))
    return row[-1]


def figures(text: str) -> str:
    """'R$ 1.299,90', '1299 reais e 90 centavos' and '1.299,90' all become comparable."""
    t = re.sub(r"(?<=\d)\.(?=\d{3})", "", text.lower())
    t = re.sub(r"(\d+)\s*reais e\s*(\d\d)\s*centavos", r"\1,\2", t)
    return re.sub(r"\b(\d{1,2})[h:](\d\d)\b", r"\1 \2", t)


def ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--language", default=None, help="pt, auto... (default: the configured one)")
    ap.add_argument("--voices", default="F1,M2")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="omnivision-speech-"))
    os.environ["XDG_CACHE_HOME"] = str(work / "cache")
    os.environ.setdefault("OMNIVISION_STUDIO_DIR", str(work / "studio"))
    from omnivision import transcribe, voice

    phrases = [(p, []) for p in PLAIN] + NUMBERS
    conditions = {"clean": "", "noise 10 dB": "0.06", "noise 0 dB": "0.19", "12 s of silence first": "lead"}
    report: dict = {"language": args.language or "default", "conditions": {}}
    for speaker in args.voices.split(","):
        clips = [voice.narrate(text, voice=speaker, language="pt", enhance=False)["path"] for text, _ in phrases]
        for label, how in conditions.items():
            row = report["conditions"].setdefault(label, {"word_errors": 0, "words": 0, "char_errors": 0, "chars": 0,
                                                          "numbers_right": 0, "numbers": 0, "languages": [], "seconds": 0.0,
                                                          "audio_s": 0.0, "start_error_s": []})
            for i, ((text, expected), clip) in enumerate(zip(phrases, clips)):
                out = work / f"{speaker}_{label.split()[0]}_{how}_{i}.wav"
                if how == "lead":
                    ff("-i", clip, "-af", "adelay=12000:all=1", "-ar", "16000", "-ac", "1", str(out))
                elif how:
                    ff("-i", clip, "-f", "lavfi", "-i", f"anoisesrc=a={how}:c=pink:r=44100:d=60", "-filter_complex",
                       "[0][1]amix=inputs=2:duration=first:normalize=0", "-ar", "16000", "-ac", "1", str(out))
                else:
                    ff("-i", clip, "-ar", "16000", "-ac", "1", str(out))
                started = time.monotonic()
                got = transcribe.transcribe(str(out), args.language)
                row["seconds"] += time.monotonic() - started
                row["audio_s"] += float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                                        str(out)], capture_output=True, text=True, check=True, encoding="utf-8").stdout)
                row["languages"].append(got["language"])
                if expected:
                    said = figures(got["text"])
                    row["numbers"] += len(expected)
                    row["numbers_right"] += sum(bool(re.search(rf"(?<![\d,]){re.escape(n)}(?!\d|,\d)", said)) for n in expected)
                    if label == "clean":
                        row.setdefault("heard", []).append(got["text"])
                else:
                    ref, hyp = norm(text).split(), norm(got["text"]).split()
                    row["word_errors"] += errors(ref, hyp)
                    row["words"] += len(ref)
                    row["char_errors"] += errors(list(norm(text)), list(norm(got["text"])))
                    row["chars"] += len(norm(text))
                if how == "lead" and got["segments"]:
                    row["start_error_s"].append(round(got["segments"][0]["start"] - 12.0, 2))

    invented = {}
    for name, source in {"silence": "anullsrc=r=16000:cl=mono", "tones": "aevalsrc='0.2*sin(2*PI*220*t)+0.2*sin(2*PI*330*t)':s=16000",
                         "noise": "anoisesrc=a=0.1:c=pink:r=16000"}.items():
        out = work / f"{name}.wav"
        ff("-f", "lavfi", "-i", source, "-t", "20", str(out))
        invented[name] = transcribe.transcribe(str(out), args.language)["text"]
    report["invented_text"] = invented
    for label, row in report["conditions"].items():
        row["wer"] = round(row.pop("word_errors") / row["words"], 3)
        row["cer"] = round(row.pop("char_errors") / row["chars"], 3)
        row["languages"] = {x: row["languages"].count(x) for x in set(row["languages"])}
        row["seconds_per_audio_minute"] = round(row.pop("seconds") * 60 / row.pop("audio_s"), 1)
        starts = row.pop("start_error_s")
        row["median_start_error_s"] = sorted(starts)[len(starts) // 2] if starts else None
        print(f"{label:22} WER {row['wer']:.1%}  CER {row['cer']:.1%}  numbers {row['numbers_right']}/{row['numbers']}  "
              f"languages {row['languages']}  start error {row['median_start_error_s']}  {row['seconds_per_audio_minute']} s/min")
    print("invented on no speech:", invented)
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
