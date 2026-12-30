"""Narração local, limpeza de voz, edição, mixagem e masterização de áudio (sempre em arquivos novos)."""

from __future__ import annotations

import difflib
import functools
import itertools
import json
import re
import threading
from pathlib import Path

import numpy as np

from . import projects, timeline as T
from .brl import speak_large, speak_prices
from .audio import analyze_audio, detect_speech, export_dir, loudness
from .core import OmniError, config, digest, ffmpeg_input, heavy_slot, report, run, safe_output, safe_path, tool, write_atomic
from .media import get_metadata
from .models import find_whisper_model, path_of, require

VOICES = {"F1": 0, "F2": 1, "F3": 2, "F4": 3, "F5": 4, "M1": 5, "M2": 6, "M3": 7, "M4": 8, "M5": 9}
LANGS = ("en ko ja ar bg cs da de el es et fi fr hi hr hu id it lt lv nl pl pt ro ru sk sl sv tr uk vi").split()
NOTE = ("Voz sintética local. A licença do modelo (OpenRAIL-M) permite uso comercial, mas proíbe imitar pessoas sem "
        "consentimento e publicar sem deixar claro que o conteúdo foi gerado por máquina.")
_engine, _lock = None, threading.Lock()


def _tts():
    global _engine
    import sherpa_onnx as so
    if _engine is None:
        d = require("tts-supertonic")
        part = lambda n: str(d / n)
        model = so.OfflineTtsSupertonicModelConfig(
            part("duration_predictor.int8.onnx"), part("text_encoder.int8.onnx"), part("vector_estimator.int8.onnx"),
            part("vocoder.int8.onnx"), part("tts.json"), part("unicode_indexer.bin"), part("voice.bin"))
        _engine = so.OfflineTts(so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(supertonic=model, num_threads=config().threads)))
    return _engine


def unload() -> None:
    global _engine
    with _lock:
        _engine = None


def list_voices() -> dict:
    """Vozes locais disponíveis, com altura medida, e o que não está instalado."""
    return {"installed": path_of("tts-supertonic") is not None, "voices": list(VOICES), "languages": LANGS, "note": NOTE,
            "own_voice": "Grave a narração e use clean_voice; clonagem de voz não está instalada."}


_UNITS = ("zero um dois três quatro cinco seis sete oito nove dez onze doze treze quatorze quinze dezesseis dezessete "
          "dezoito dezenove").split()
_TENS = "vinte trinta quarenta cinquenta sessenta setenta oitenta noventa".split()
_HUNDREDS = "cento duzentos trezentos quatrocentos quinhentos seiscentos setecentos oitocentos novecentos".split()


def _number(n: int) -> str:
    """0 a 999.999.999 por extenso."""
    if n < 20:
        return _UNITS[n]
    if n < 100:
        return _TENS[n // 10 - 2] + (f" e {_UNITS[n % 10]}" if n % 10 else "")
    if n < 1000:
        return "cem" if n == 100 else _HUNDREDS[n // 100 - 1] + (f" e {_number(n % 100)}" if n % 100 else "")
    size, one, many = (1_000_000, "um milhão", "milhões") if n >= 1_000_000 else (1000, "mil", "mil")
    head, rest = divmod(n, size)
    words = one if head == 1 else f"{_number(head)} {many}"
    if not rest:
        return words
    return words + (" e " if rest < 100 or not rest % 100 else " ") + _number(rest)


def _cardinal(digits: str) -> str:
    if len(digits) > 9 or (len(digits) > 1 and digits[0] == "0"):  # telefone, código: dígito a dígito
        return " ".join(_UNITS[int(d)] for d in digits)
    return _number(int(digits))


def _hours(n: int) -> str:
    return " ".join({"um": "uma", "dois": "duas"}.get(w, w) for w in _number(n).split()) + (" hora" if n == 1 else " horas")


# Como dizer nomes que o sintetizador lê errado em português. Escolhidas por transcrição de volta, não por escuta.
SAY = {"ChatGPT": "chat gê pê tê", "Claude": "Clôde", "GitHub": "guít hãb", "FFmpeg": "éfe éfe eme pegue",
       "Kdenlive": "quêi den laive", "Pix": "pics", "API": "á pê í", "IA": "i á", "USB": "u ésse bê"}
LETTERS = dict(zip("BCDFGHJKLMNPQRSTVWXYZ", ("bê cê dê éfe gê agá jota cá éle ême êne pê quê érre ésse tê vê dáblio xis ípsilon zê").split()))
NOT_SPELLED = {"KM", "KG", "CM", "MM", "ML", "MG", "KW", "XX", "XL", "DR", "SR", "SRS", "DRS"}
_VERSION = re.compile(r"(?<![\w.,$])(?<!\$ )(\d{1,3}(?:\.\d{1,2}){2,3}|\d{1,2}\.\d)(?:[ -]?(rc|beta|alpha)[ .-]?(\d*))?(?![\w,]|\.\d| ?%)", re.I)


def _version(m: re.Match) -> str:
    said = " ponto ".join(_cardinal(n) for n in m[1].split("."))
    stage = {"rc": " érre cê", "beta": " beta", "alpha": " alfa"}.get((m[2] or "").lower(), "")
    return said + stage + (f" {_cardinal(m[3])}" if m[3] else "")


def pronounce(text: str, say: dict[str, str] | None = None) -> str:
    """Troca nomes, siglas e versões pela forma falada. `say` vem primeiro e vale mais que a tabela padrão."""
    for term, spoken in [*(say or {}).items(), *((t, s) for t, s in SAY.items() if t not in (say or {}))]:
        exact = term.isupper()  # "IA" é sigla, "ia" é verbo
        text = re.sub(rf"(?<!\w){re.escape(term)}(?!\w)", lambda _, s=spoken: s, text, flags=0 if exact else re.I)
    text = _VERSION.sub(_version, text)
    return re.sub(r"(?<!\w)[B-DF-HJ-NP-TV-Z]{2,5}(?!\w)",
                  lambda m: m[0] if m[0] in NOT_SPELLED else " ".join(LETTERS[c] for c in m[0]), text)


def _spoken(text: str, language: str, say: dict[str, str] | None = None) -> str:
    """Escreve por extenso o que o sintetizador costuma ler errado em português (ele troca e engole algarismos)."""
    if language != "pt":
        for term, spoken in (say or {}).items():
            text = re.sub(rf"(?<!\w){re.escape(term)}(?!\w)", lambda _, s=spoken: s, text)
        return text
    text = re.sub(r"(\d)\.(\d{1,2})(?= ?%)", r"\1,\2", text)  # "99.9%"
    text = pronounce(text, say)
    text = speak_prices(speak_large(text))
    text = re.sub(r"\b([01]?\d|2[0-3])(?:h|:)([0-5]\d)\b", lambda m: _hours(int(m[1])) + (f" e {_number(int(m[2]))}" if int(m[2]) else ""), text)
    text = re.sub(r"\b([01]?\d|2[0-3])h\b", lambda m: _hours(int(m[1])), text)
    text = re.sub(r"(\d)\s?%", r"\1 por cento", text)
    text = re.sub(r"(?<!\w)\d{1,3}(?:\.\d{3})+(?!\w)", lambda m: m[0].replace(".", ""), text)
    text = re.sub(r"(?<![\w.,])(\d+),(\d+)(?!\w)", lambda m: f"{_cardinal(m[1])} vírgula {_cardinal(m[2])}", text)
    return re.sub(r"(?<!\w)\d+(?!\w)", lambda m: _cardinal(m[0]), text)


def _sentences(text: str) -> list[str]:
    parts = [s.strip() for s in re.split(r"(?<=[.!?…])\s+|\n+", text) if s.strip()]
    out = []
    for s in parts:  # frase longa demais perde naturalidade: quebra na vírgula
        while len(s) > 220 and (cut := s.rfind(",", 60, 220)) > 0:
            out.append(s[:cut + 1])
            s = s[cut + 1:].strip()
        out.append(s)
    return out


def _heard(text: str, language: str) -> list[str]:
    """Palavras para comparar o pedido com a transcrição; o transcritor escreve "tá" como "está" e "pra" como "para"."""
    words = re.findall(r"\w+", _spoken(text, language).lower())
    return [{"tá": "está", "pra": "para"}.get(w, w) for w in words] if language == "pt" else words


def _melody(y: np.ndarray, sr: int) -> tuple[float, float]:
    """(variação de altura, subida no fim) da fala, em semitons."""
    import librosa
    f0 = librosa.pyin(librosa.resample(y, orig_sr=sr, target_sr=16000), fmin=80, fmax=450, sr=16000,
                      frame_length=1024, hop_length=160)[0]
    v = f0[~np.isnan(f0)]
    if len(v) < 30:
        return 0.0, 0.0
    return float(np.std(12 * np.log2(v / np.median(v)))), float(12 * np.log2(np.median(v[-10:]) / np.median(v[-30:-20])))


def _kept_take(key: str, record) -> tuple[np.ndarray, int, float]:
    """A tomada escolhida de uma frase, guardada no cache: corrigir uma frase do roteiro não regrava as outras."""
    box = config().cache_dir / "content" / f"voz-{key}"
    audio, meta = box / "tomada.npy", box / "tomada.json"
    if meta.is_file():
        try:
            info = json.loads(meta.read_text(encoding="utf-8"))
            return np.load(audio, allow_pickle=False), info["take"], info["match"]
        except (OSError, ValueError, KeyError):
            pass  # cache estragado: grava de novo
    y, take, match = record()
    box.mkdir(parents=True, exist_ok=True)
    np.save(audio, y)
    write_atomic(meta, json.dumps({"take": take, "match": match}))  # por último: só vale com o áudio inteiro
    return y, take, match


def _soft_edges(y: np.ndarray, sr: int) -> np.ndarray:
    """Entrada de 4 ms e saída de 12 ms: a fala que termina ainda soando não estala na emenda."""
    y, a, b = y.copy(), min(len(y), sr // 250), min(len(y), sr * 12 // 1000)
    y[:a] *= np.linspace(0, 1, a, dtype=np.float32)
    y[len(y) - b:] *= np.linspace(1, 0, b, dtype=np.float32)
    return y


def _said(line: str, say: dict[str, str]) -> str:
    """Frase para comparar com a transcrição, já com a pronúncia pedida pela pessoa."""
    for term, spoken in say.items():
        line = re.sub(rf"(?<!\w){re.escape(term)}(?!\w)", lambda _, s=spoken: s, line, flags=re.I)
    return line


def _best_take(synth, line: str, seed: int, language: str, scratch: Path) -> tuple[np.ndarray, int, float]:
    """(amostras, tomada, concordância): quatro tomadas, ou até oito enquanto a transcrição não bater com o pedido.

    Vence a que o transcritor local entende melhor; no empate, a pergunta que sobe mais no fim ou a frase
    com mais variação de altura. A concordância é da transcrição, não um julgamento de como soa.
    """
    from .transcribe import transcribe
    want = _heard(line, language)

    def record(take: int) -> tuple[float, int, np.ndarray, int]:
        y, sr = synth((seed + take) % 2 ** 28)
        spread, rise = _melody(y, sr)
        return (rise if line.endswith("?") else spread), take, y, sr

    def understood(y: np.ndarray, sr: int) -> float:
        _write(scratch, y, sr)
        try:
            segments = transcribe(str(scratch), language, force=True)["segments"]
        finally:
            scratch.unlink(missing_ok=True)
        got = _heard(" ".join(x["text"] for x in segments), language)
        if "".join(want) == "".join(got):  # "omni vision" é "OmniVision"
            return 1.0
        return round(difflib.SequenceMatcher(None, want, got, autojunk=False).ratio(), 3)

    # Transcrever é o passo caro. Indo da melodia mais viva para a menos viva, a primeira tomada com
    # concordância total já é a vencedora: nenhuma das outras quatro poderia superá-la.
    four = sorted((record(t) for t in range(4)), key=lambda r: (-r[0], r[1]))
    best: tuple[tuple[float, float], np.ndarray, int] | None = None
    for melody, take, y, sr in itertools.chain(four, (record(t) for t in range(4, 8))):
        score = (understood(y, sr), melody)
        if best is None or score > best[0]:
            best = score, y, take
        if score[0] == 1:
            break
    assert best is not None
    return best[1], best[2], best[0][0]


def _word_times(text: str, start: float, y: np.ndarray, sr: int) -> list[dict]:
    """Tempos aproximados das palavras: tempo da frase repartido pelo tamanho, com pausa na pontuação."""
    words = text.split()
    loud = np.flatnonzero(np.abs(y) > max(np.abs(y).max() * 0.03, 1e-4))
    a, b = (loud[0] / sr, loud[-1] / sr) if len(loud) else (0, len(y) / sr)
    weight = np.array([len(re.sub(r"\W", "", w)) + 1.5 + (3 if w[-1] in ",;:" else 0) for w in words], float)
    edges = a + np.concatenate([[0], np.cumsum(weight) / weight.sum()]) * (b - a)
    return [{"w": w, "start": round(start + float(s), 3), "end": round(start + float(e), 3)}
            for w, s, e in zip(words, edges[:-1], edges[1:])]


def _write(path: Path, y: np.ndarray, sr: int) -> Path:
    import soundfile as sf
    sf.write(safe_output(path), y, sr, "PCM_24")
    return path


def narrate(text: str, voice: str = "F1", language: str = "pt", speed: float = 1.0, pause: float = 0.35,
            project: str = "", steps: int = 8, enhance: bool = True, style: str = "",
            pronunciation: dict[str, str] | None = None) -> dict:
    """Narração local em WAV com os tempos de cada frase e palavra (prontos para legenda). voice: F1–F5, M1–M5.

    style="natural": grava várias tomadas de cada frase, escolhe pela transcrição local e pela altura medida e usa
    pausas mais curtas, conforme a pontuação. Leva várias vezes mais tempo e precisa do modelo de transcrição.
    pronunciation: {"Nome": "como se diz"}; as legendas e os tempos continuam com o texto original.
    """
    if voice not in VOICES:
        raise OmniError(f"Voz deve ser uma de: {', '.join(VOICES)}")
    if language not in LANGS:
        raise OmniError(f"Idioma deve ser um de: {', '.join(LANGS)}")
    if not 0.6 <= speed <= 1.8 or not 0 <= pause <= 3 or not 2 <= steps <= 32:
        raise OmniError("speed vai de 0.6 a 1.8, pause de 0 a 3 s e steps de 2 a 32.")
    if style not in ("", "natural"):
        raise OmniError('style deve ser "" ou "natural".')
    say = {str(k): str(v) for k, v in (pronunciation or {}).items() if str(k).strip()}
    lines = _sentences(text)
    if not lines or len(text) > 20000:
        raise OmniError("O texto deve ter entre 1 e 20.000 caracteres.")
    import sherpa_onnx as so
    name = f"narracao_{voice}_{digest(['brl-v1', text, voice, language, speed, pause, steps, enhance] + [style] * bool(style) + [say] * bool(say))[:8]}.wav"
    out = projects.out_file(project, "editable", name) if project else config().exports_dir / "narracao" / name
    blocks, chunks, at = [], [], 0.0
    with heavy_slot(), _lock:
        tts = _tts()
        sr = tts.sample_rate
        for i, line in enumerate(lines):
            report(i / len(lines), f"frase {i + 1}/{len(lines)}")
            # semente tirada do texto: o motor sorteia o ruído, e o mesmo pedido tem de dar o mesmo áudio
            seed = str(int(digest([line, voice, language])[:7], 16))

            def synth(seed: int, line: str = line) -> tuple[np.ndarray, int]:
                cfg = so.GenerationConfig()
                cfg.sid, cfg.speed, cfg.num_steps = VOICES[voice], speed, steps
                cfg.extra = {"lang": language, "seed": str(seed)}
                y = np.array(tts.generate(_spoken(line, language, say), cfg).samples, np.float32)
                if not len(y) or not np.isfinite(y).all():
                    raise OmniError(f"O sintetizador não gerou áudio para: {line[:60]}")
                loud = np.flatnonzero(np.abs(y) > max(np.abs(y).max() * 0.01, 1e-4))
                if not loud.size:
                    raise OmniError(f"O sintetizador gerou apenas silêncio em: {line[:60]}")
                return y[max(0, loud[0] - sr // 25):loud[-1] + sr // 12], sr

            chosen = {}
            if style:
                key = digest(["v1", _spoken(line, language, say), line, voice, language, speed, steps, (path_of("tts-supertonic") or out).name,
                              (find_whisper_model() or out).name])
                y, take, match = _kept_take(key, functools.partial(_best_take, synth, _said(line, say), int(seed), language,
                                                                   out.with_name(f".{out.stem}_take.wav")))
                y = _soft_edges(y, sr)
                chosen = {"take": take, "asr_match": match}
            else:
                y = synth(int(seed))[0]
            blocks.append({"text": line, "start": round(at, 3), "end": round(at + len(y) / sr, 3), "words": _word_times(line, at, y, sr)} | chosen)
            share = 1.0 if line[-1] in ".!?…" else 0.5
            if style:  # as margens do motor já somam ~0,12 s à pausa
                share = 0.75 if line[-1] == "?" else 0.5 if line[-1] in ".!…" else 0.25
            gap = pause * share if i < len(lines) - 1 else 0
            chunks += [y, np.zeros(int(gap * sr), np.float32)]
            at += (len(y) + int(gap * sr)) / sr
    if enhance:
        raw = _write(out.with_name(f".{out.stem}_raw.wav"), np.concatenate(chunks), sr)
        try:
            _filter(raw, out, "highpass=f=70,acompressor=threshold=-20dB:ratio=2.2:attack=8:release=120", -16, -1.5)
        finally:
            raw.unlink(missing_ok=True)
    else:
        _write(out, np.concatenate(chunks), sr)
    return {"path": str(out), "voice": voice, "duration_s": round(at, 2), "loudness": loudness(str(out)),
            "blocks": blocks, "words": [w for b in blocks for w in b["words"]], "note": NOTE}


# -------------------------------------------------------------------------- tratamento de voz
def _filter(src: Path, out: Path, chain: str, lufs: float, peak: float) -> None:
    """Aplica a cadeia e normaliza em duas passagens (medida real, ganho linear)."""
    limit = 10 ** ((peak - 0.3) / 20)
    gain = 0.0
    for _ in range(3):
        full = ",".join(x for x in (chain, f"volume={gain:.2f}dB", "aresample=192000",
                                    f"alimiter=limit={limit:.5f}:attack=3:release=80:level=disabled", "aresample=48000") if x)
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *ffmpeg_input(src), "-vn", "-af", full, "-c:a", "pcm_s24le", str(out)])
        got = loudness(str(out)).get("integrated_lufs")
        if got is None or got < -69 or abs(lufs - got) < 0.4:
            break
        gain = float(np.clip(gain + lufs - got, -30, 40))


def _afftdn(options: str) -> str:
    """O afftdn entrega a saída 1200 amostras (25 ms) atrasada a 48 kHz: repõe o fim e corta o começo, sem mudar a duração."""
    return f"aresample=48000,apad=pad_len=1200,afftdn={options},atrim=start_sample=1200,asetpts=N/SR/TB"


def _bands(path: Path) -> dict:
    """Energia média por faixa, em dB relativos ao total."""
    from .media import audio_samples
    y = audio_samples(path, 44100, 1, 0, 300)
    n = 4096
    if len(y) < n:
        raise OmniError("Áudio curto demais para tratar.")
    frames = np.lib.stride_tricks.sliding_window_view(y, n)[::n] * np.hanning(n)
    p = (np.abs(np.fft.rfft(frames, axis=1)) ** 2).mean(axis=0)
    f = np.fft.rfftfreq(n, 1 / 44100)
    share = lambda a, b: round(float(10 * np.log10(p[(f >= a) & (f < b)].sum() / p.sum() + 1e-12)), 1)
    return {"sub": share(20, 60), "bass": share(60, 200), "low_mid": share(200, 500), "mid": share(500, 2000),
            "presence": share(2000, 5000), "sibilance": share(5000, 9000), "air": share(9000, 16000)}


def _odds_db(share_db: float) -> float:
    p = min(10 ** (share_db / 10), 0.999)
    return float(10 * np.log10(p / (1 - p) + 1e-12))


def _floor_db(path: Path) -> tuple[float, float]:
    """(ruído de fundo, nível da fala) em dB, medidos nos trechos sem e com voz."""
    from .media import audio_samples
    y = audio_samples(path, 16000, 1, 0, 600)
    talk = np.zeros(len(y), bool)
    for s in detect_speech(str(path))["segments"]:
        talk[int(s["start"] * 16000):int(s["end"] * 16000)] = True
    db = lambda x: float(20 * np.log10(np.sqrt((x ** 2).mean()) + 1e-9)) if len(x) > 1600 else None
    speech = db(y[talk]) if talk.any() else None
    noise = db(y[~talk])
    if noise is None:  # fala contínua: usa os 5% mais quietos
        hop = 320
        rms = np.sqrt((y[:len(y) // hop * hop].reshape(-1, hop) ** 2).mean(axis=1))
        noise = float(20 * np.log10(np.percentile(rms, 5) + 1e-9))
    return noise, speech if speech is not None else db(y) or -90.0


def _denoise(src: Path, out: Path, limit_db: float) -> None:
    """Rede neural de limpeza de fala em blocos com sobreposição; `limit_db` preserva um resto de ambiente."""
    import sherpa_onnx as so
    from .media import audio_samples
    rate, block, lap = 48000, 48000 * 30, 48000 // 2
    y = audio_samples(src, rate, 1)
    net = so.OfflineSpeechDenoiserDpdfNetModelConfig(str(require("speech-denoiser")), limit_db)
    tool_ = so.OfflineSpeechDenoiser(so.OfflineSpeechDenoiserConfig(so.OfflineSpeechDenoiserModelConfig(dpdfnet=net, num_threads=config().threads)))
    done = np.zeros(len(y) + rate, np.float32)
    ramp = np.linspace(0, 1, lap, dtype=np.float32)
    for i in range(0, max(1, len(y) - lap), block):
        part = y[i:i + block + lap]
        z = np.array(tool_.run(part, rate).samples, np.float32)[:len(part)]
        if i:  # emenda suave entre blocos
            n = min(lap, len(z))
            z[:n] = done[i:i + n] * (1 - ramp[:n]) + z[:n] * ramp[:n]
        done[i:i + len(z)] = z
        report(min(1.0, (i + block) / len(y)), "redução de ruído")
    _write(out, done[:len(y)], rate)


def clean_voice(path: str, strength: str = "auto", target_lufs: float = -16.0, project: str = "") -> dict:
    """Limpa a fala: ruído, graves, sibilância, equilíbrio e volume, na medida do que o áudio precisa."""
    p = safe_path(path)
    if strength not in ("auto", "light", "medium", "strong"):
        raise OmniError("strength deve ser auto, light, medium ou strong.")
    noise, speech = _floor_db(p)
    snr, bands, why = speech - noise, _bands(p), []
    chain = ["highpass=f=80"]
    level = {"light": 8, "medium": 14, "strong": 22}.get(strength) or (0 if snr > 45 else 8 if snr > 32 else 14 if snr > 20 else 22)
    neural = bool(level) and path_of("speech-denoiser") is not None
    if level:
        if not neural:
            chain.append(_afftdn(f"nr={level}:nf={float(np.clip(noise, -80, -20)):.0f}:tn=1"))
        why.append(f"redução de ruído {'neural' if neural else 'espectral'} de até {level} dB (fala {snr:.0f} dB acima do fundo)")
    if bands["low_mid"] > -4:
        chain.append("equalizer=f=300:t=q:w=1:g=-2.5")
        why.append("menos médio-grave (som abafado)")
    if bands["presence"] < -16:
        chain.append("equalizer=f=3500:t=q:w=1:g=3")
        why.append("mais presença (pouca clareza)")
    if bands["sibilance"] > bands["presence"] + 1:
        chain.append("deesser=i=0.4:m=0.5:f=0.5")
        why.append("controle de sibilância")
    chain.append("acompressor=threshold=-22dB:ratio=2.5:attack=8:release=140")
    out = projects.out_file(project, "editable", f"{p.stem}_limpa.wav") if project else export_dir(p) / f"voz_limpa_{strength}_{abs(target_lufs):g}.wav"
    safe_output(out)
    raw = out.with_name(f".{out.stem}_raw.wav")
    try:
        with heavy_slot():
            if neural:
                _denoise(p, raw, float(level))
            _filter(raw if neural else p, out, ",".join(chain), target_lufs, -1.5)
    finally:
        raw.unlink(missing_ok=True)
    after_noise, after_speech = _floor_db(out)
    return {"path": str(out), "applied": why, "snr_before_db": round(snr, 1), "snr_after_db": round(after_speech - after_noise, 1),
            "bands_before": bands, "bands_after": _bands(out), "loudness": loudness(str(out)), "original": str(p)}


# ----------------------------------------------------------------------------------- edição
def edit_audio(path: str, keep: list[list[float]] | None = None, gain_db: float = 0.0, speed: float = 1.0, pitch: float = 0.0,
               fade_in: float = 0.0, fade_out: float = 0.0, fmt: str = "wav", reverse: bool = False) -> dict:
    """Edição simples: trechos a manter ([[ini, fim], ...]), ganho, velocidade, tom em semitons, fades e formato."""
    from .render import _decode, _fade, RATE
    p = safe_path(path)
    meta = get_metadata(str(p))
    if not meta["audio_tracks"]:
        raise OmniError("Arquivo sem trilha de áudio.")
    if not 0.25 <= speed <= 4 or not -24 <= pitch <= 24 or not -60 <= gain_db <= 30:
        raise OmniError("speed vai de 0.25 a 4, pitch de -24 a 24 semitons e gain_db de -60 a 30.")
    codec = {"wav": ["-c:a", "pcm_s24le"], "flac": ["-c:a", "flac"], "mp3": ["-c:a", "libmp3lame", "-q:a", "0"],
             "m4a": ["-c:a", "aac", "-b:a", "256k"], "ogg": ["-c:a", "libvorbis", "-q:a", "7"]}
    if fmt not in codec:
        raise OmniError(f"fmt deve ser um de: {', '.join(codec)}")
    total = meta["duration_s"]
    parts = []
    for a, b in keep or [[0.0, total]]:
        if not 0 <= a < b <= total + 0.05:
            raise OmniError(f"Trecho inválido: {a}–{b} (duração {total:.2f} s).")
        y = _decode(str(p), a, b - a)
        _fade(y, 0.004, 0.004)
        parts.append(y)
    y = np.concatenate(parts)
    if reverse:
        y = y[::-1].copy()
    out = safe_output(export_dir(p) / f"editado_{digest([keep, gain_db, speed, pitch, fade_in, fade_out, reverse])[:8]}.{fmt}")
    chain = [f"rubberband=tempo={speed}:pitch={2 ** (pitch / 12):.6f}"] if speed != 1 or pitch else []
    if gain_db:
        chain.append(f"volume={gain_db}dB")
    length = len(y) / RATE / speed
    if fade_in:
        chain.append(f"afade=t=in:d={fade_in}")
    if fade_out:
        chain.append(f"afade=t=out:st={max(0, length - fade_out):.3f}:d={fade_out}")
    raw = _write(out.with_name(f".{out.stem}_raw.wav"), y, RATE)
    try:
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", "-i", str(raw), *(["-af", ",".join(chain)] if chain else []), *codec[fmt], str(out)])
    finally:
        raw.unlink(missing_ok=True)
    return {"path": str(out), "duration_s": get_metadata(str(out))["duration_s"], "loudness": loudness(str(out)), "original": str(p)}


def mix_audio(tracks: list[dict], duration: float = 0.0, target_lufs: float = -14.0, true_peak_db: float = -1.0, duck_db: float = -10.0,
              project: str = "", name: str = "mixagem") -> dict:
    """Mixa faixas [{src, role: voice|music|sfx, at, gain_db, pan, fade_in, fade_out, automation, duck}] com ducking automático."""
    from .render import mix_audio as engine
    if not tracks:
        raise OmniError("Informe ao menos uma faixa.")
    lengths = [t.get("at", 0) + get_metadata(str(safe_path(t.get("src", ""))))["duration_s"] for t in tracks]
    tl = T.validate({"width": 320, "height": 320, "video": [{"src": "color:#000000", "duration": duration or max(lengths)}], "audio": tracks,
                     "mix": {"target_lufs": target_lufs, "true_peak_db": true_peak_db, "duck_db": duck_db}})
    file = f"{projects.slug(name)}.wav"
    out = projects.out_file(project, "exports", file) if project else config().exports_dir / "mixagens" / f"{projects.slug(name)}_{digest(tl)[:8]}.wav"
    safe_output(out)
    with heavy_slot():
        info = engine(tl, out)
    voices = [t["src"] for t in tl["audio"] if t["role"] == "voice"]
    return {"path": str(out), "duration_s": round(T.duration(tl), 2), "result": info, "tracks": len(tracks),
            "ducking": bool(voices) and any(t["duck"] for t in tl["audio"] if t["role"] != "voice")}


# faixas medidas em masters equilibrados: usadas só para detectar excesso, não para impor uma curva
LIMITS = {"sub": (-30, -5), "bass": (-12, -2.5), "low_mid": (-14, -4), "mid": (-14, -3.5), "presence": (-24, -7), "air": (-42, -14)}
CENTER = {"sub": 45, "bass": 110, "low_mid": 300, "mid": 1000, "presence": 3200, "air": 12000}


def master_audio(path: str, target_lufs: float = -14.0, true_peak_db: float = -1.0, project: str = "", reference: str = "") -> dict:
    """Masterização medida: corrige só faixas fora do normal (ou do que a referência tem), cola e limita."""
    p = safe_path(path)
    before, bands = analyze_audio(str(p)), _bands(p)
    goal = _bands(safe_path(reference)) if reference else None
    chain, why = ["highpass=f=22"], []
    for k, (lo, hi) in LIMITS.items():
        if goal:
            lo, hi = goal[k] - 1.5, goal[k] + 1.5
        # o ganho que leva a faixa de uma fração do total a outra é a diferença entre as chances p/(1-p)
        off = _odds_db(bands[k]) - _odds_db(hi) if bands[k] > hi else _odds_db(bands[k]) - _odds_db(lo) if bands[k] < lo else 0
        g = float(np.clip(-off * 0.5, -3, 3))
        if abs(g) >= 0.4 and bands[k] > -60:
            chain.append(f"equalizer=f={CENTER[k]}:t=o:w=1.4:g={g:.1f}")
            why.append(f"{k}: {bands[k]} dB, ajuste de {g:+.1f} dB em {CENTER[k]} Hz")
    crest = before.get("crest_factor_db") or 0
    if crest > 16:
        chain.append("acompressor=threshold=-18dB:ratio=1.8:attack=25:release=180:knee=6")
        why.append(f"cola suave (crista de {crest} dB)")
    out = projects.out_file(project, "exports", f"{p.stem}_master.wav") if project else export_dir(p) / f"master_{abs(target_lufs):g}{'_ref' if reference else ''}.wav"
    safe_output(out)
    with heavy_slot():
        _filter(p, out, ",".join(chain), target_lufs, true_peak_db)
    after = loudness(str(out))
    warn = [] if abs((after.get("integrated_lufs") or 0) - target_lufs) < 1 else [
        "Não chegou ao volume pedido sem distorcer; o limitador segurou os picos."]
    return {"path": str(out), "applied": why or ["só volume e limitador: o equilíbrio já estava dentro do normal"],
            "before": loudness(str(p)), "after": after, "bands_before": bands, "bands_after": _bands(out), "warnings": warn, "original": str(p)}
