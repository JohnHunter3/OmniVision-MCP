"""Motores generativos opcionais: descoberta, seleção com razão e execução isolada com validação.

Um provedor real (narração local Supertonic) e um simulador determinístico para testes. O motor roda em um
processo próprio, para que timeout e cancelamento interrompam a inferência; o artefato só é promovido depois
de validado, e nunca sobrescreve um arquivo existente.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path

from . import core, models, voice as voices
from .core import OmniError, config, digest, heavy_slot, ram_available_mb, safe_output, write_atomic

MAX_CHARS = 5000
MAX_OUTPUT_MB = 200
MAX_DURATION_S = 900
TIMEOUT_S = 600


@dataclass(frozen=True)
class Provider:
    name: str
    modality: str
    license: str
    ram_mb: int   # RAM livre exigida (pico medido do processo, com folga)
    disk_mb: int  # livre além de min_free_disk_gb
    simulator: bool = False
    vram_mb: int = 0  # os dois atuais rodam só na CPU


PROVIDERS = {p.name: p for p in (
    Provider("supertonic", "narration", f"{models.CATALOG['tts-supertonic'][3]} (modelo); proíbe imitar pessoas sem "
             "consentimento e exige avisar que o conteúdo é sintético", ram_mb=700, disk_mb=200),
    Provider("simulator", "narration", "sem modelo: tom senoidal gerado pelo próprio OmniVision, só para testes",
             ram_mb=100, disk_mb=50, simulator=True),
)}


def _missing(p: Provider) -> list[str]:
    """O que falta instalar para o provedor estar configurado."""
    if p.simulator:
        return []
    out = []
    if not find_spec("sherpa_onnx"):
        out.append("pacote Python sherpa-onnx")
    if not models.path_of("tts-supertonic"):
        out.append("modelo tts-supertonic (omnivision models install tts-supertonic)")
    if not shutil.which("ffmpeg"):
        out.append("ffmpeg")
    return out


def _unavailable(p: Provider, language: str = "") -> str:
    """Razão para não usar agora ("" = disponível)."""
    if missing := _missing(p):
        return "falta " + ", ".join(missing)
    if language and not p.simulator and language not in voices.LANGS:
        return f"idioma '{language}' não suportado"
    if (free := ram_available_mb()) < p.ram_mb:
        return f"memória insuficiente: {free} MB livres, precisa de {p.ram_mb} MB"
    data = config().data_dir
    need = p.disk_mb + config().min_free_disk_gb * 1024
    if (disk := shutil.disk_usage(data if data.exists() else Path.home()).free / 1024**2) < need:
        return f"disco insuficiente: {disk:.0f} MB livres, precisa de {need:.0f} MB"
    return ""


def _tested_file() -> Path:
    return config().data_dir / "providers_tested.json"


def _tested() -> dict:
    try:
        data = json.loads(_tested_file().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def list_generators(modality: str = "") -> dict:
    """Motores generativos opcionais: modalidade, requisitos, licença, configurado, disponível e já testado aqui."""
    tested, out = _tested(), []
    for p in PROVIDERS.values():
        if modality and p.modality != modality:
            continue
        reason = _unavailable(p)
        out.append({"name": p.name, "modality": p.modality, "simulator": p.simulator, "license": p.license,
                    "requirements": {"ram_mb": p.ram_mb, "disk_mb": p.disk_mb, "vram_mb": p.vram_mb, "network": False},
                    "configured": not _missing(p), "available": not reason, "unavailable_reason": reason,
                    "tested": tested.get(p.name)})  # última geração validada nesta máquina, ou None
    return {"generators": out}


def select_generator(modality: str = "narration", language: str = "pt", provider: str = "") -> dict:
    """Escolhe o motor para uma modalidade, com a razão e as alternativas. O simulador só entra se pedido pelo nome."""
    pool = {p.name: p for p in PROVIDERS.values() if p.modality == modality}
    if not pool:
        raise OmniError(f"Modalidade sem motor: {modality}. Disponíveis: {', '.join(sorted({p.modality for p in PROVIDERS.values()}))}")
    if provider and provider not in pool:
        raise OmniError(f"Motor desconhecido para {modality}: {provider}. Há: {', '.join(pool)}")
    state = {n: _unavailable(p, language) for n, p in pool.items()}
    wanted = [provider] if provider else [n for n, p in pool.items() if not p.simulator]
    chosen = next((n for n in wanted if not state[n]), "")
    if not chosen:
        raise OmniError("Nenhum motor disponível: " + "; ".join(f"{n}: {state[n]}" for n in wanted))
    if pool[chosen].simulator:
        reason = "pedido pelo nome; é um simulador, não produz fala"
    else:
        reason = ("pedido pelo nome; " if provider else "") + "local, sem rede, requisitos atendidos"
    return {"provider": chosen, "simulator": pool[chosen].simulator, "reason": reason, "license": pool[chosen].license,
            "alternatives": [{"name": n, "simulator": p.simulator, "available": not state[n],
                              "why_not": state[n] or ("simulador: só quando pedido pelo nome" if p.simulator else "segunda opção")}
                             for n, p in pool.items() if n != chosen]}


def _command(job: Path) -> list[str]:
    safe = ["-P"] if sys.version_info >= (3, 11) else []  # não importar da pasta atual
    return [sys.executable, *safe, "-m", "omnivision.providers", str(job)]


def _response(stdout: bytes) -> dict:
    """Última linha do stdout do motor (bibliotecas podem escrever antes dela)."""
    lines = stdout.decode(errors="replace").strip().splitlines()
    try:
        data = json.loads(lines[-1])
        if data["ok"] is not True or not isinstance(data["duration_s"], (int, float)):
            raise ValueError
    except (IndexError, KeyError, TypeError, ValueError):
        raise OmniError("Resposta malformada do motor.") from None
    return data


def _validate(path: Path, duration: float) -> dict:
    """WAV íntegro, com som, dentro dos limites e coerente com o que o motor declarou."""
    import numpy as np
    import soundfile as sf
    if not path.is_file() or path.is_symlink() or not path.stat().st_size:
        raise OmniError("O motor não gerou saída.")
    size = path.stat().st_size
    if size > MAX_OUTPUT_MB * 1024**2:
        raise OmniError(f"Saída acima do limite de {MAX_OUTPUT_MB} MB.")
    with path.open("rb") as fh:
        head = fh.read(12)
    if head[:4] != b"RIFF" or head[8:] != b"WAVE" or int.from_bytes(head[4:8], "little") + 8 > size:
        raise OmniError("Saída corrompida ou truncada (não é um WAV íntegro).")
    try:
        y, sr = sf.read(path, dtype="float32")
    except RuntimeError as exc:
        raise OmniError(f"Saída ilegível: {exc}") from exc
    seconds = len(y) / sr
    if not 0.1 <= seconds <= MAX_DURATION_S or not np.isfinite(y).all() or np.abs(y).max() < 1e-3:
        raise OmniError("Saída vazia, muda ou fora do limite de duração.")
    if abs(seconds - duration) > 0.5:
        raise OmniError(f"Resposta malformada: motor declarou {duration} s e o arquivo tem {seconds:.2f} s.")
    return {"duration_s": round(seconds, 2), "sample_rate": sr, "bytes": size}


def generate_asset(text: str, modality: str = "narration", voice: str = "F1", language: str = "pt", speed: float = 1.0,
                   provider: str = "", output: str = "", timeout_s: float = TIMEOUT_S) -> dict:
    """Gera um artefato com um motor local, em processo isolado; só entrega se a saída passar na validação."""
    if not text.strip() or len(text) > MAX_CHARS:
        raise OmniError(f"O texto deve ter entre 1 e {MAX_CHARS} caracteres.")
    if voice not in voices.VOICES:
        raise OmniError(f"Voz deve ser uma de: {', '.join(voices.VOICES)}")
    if not 0.6 <= speed <= 1.8 or not 0 < timeout_s <= config().timeout_s:
        raise OmniError(f"speed vai de 0.6 a 1.8 e timeout_s de 0 a {config().timeout_s} s.")
    choice = select_generator(modality, language, provider)
    p = PROVIDERS[choice["provider"]]
    request = {"provider": p.name, "text": text, "voice": voice, "language": language, "speed": speed}
    default = config().exports_dir / "providers" / f"{p.name}_{digest(request)[:10]}_{time.time_ns()}.wav"
    out = safe_output(Path(output) if output else default)
    if out.suffix.lower() != ".wav":
        raise OmniError("A saída da narração deve ser um arquivo .wav.")
    if out.exists():
        raise OmniError(f"Já existe e não será sobrescrito: {out}")
    src = str(Path(__file__).resolve().parents[1])
    env = os.environ | {"PYTHONPATH": os.pathsep.join(x for x in (src, os.environ.get("PYTHONPATH")) if x)}
    started = time.monotonic()
    # a fila pesada é do processo pai: o filho não a pede de novo, e o cancelamento vale também na espera
    with heavy_slot(), tempfile.TemporaryDirectory(prefix=".gen-", dir=out.parent) as stage:
        staged = Path(stage) / "out.wav"
        job = Path(stage) / "job.json"
        job.write_text(json.dumps(request | {"out": str(staged)}))
        done = core.run(_command(job), timeout=timeout_s, env=env)
        data = _response(done.stdout)
        info = _validate(staged, data["duration_s"])
        try:
            os.link(staged, out)  # promoção atômica; falha se o destino surgiu nesse meio-tempo
        except FileExistsError:
            raise OmniError(f"Já existe e não será sobrescrito: {out}") from None
    seconds = round(time.monotonic() - started, 2)
    peak = data.get("peak_ram_mb")
    record = {"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "seconds": seconds, "audio_s": info["duration_s"], "peak_ram_mb": peak}
    write_atomic(_tested_file(), json.dumps(_tested() | {p.name: record}))
    return {"path": str(out), "provider": p.name, "simulator": p.simulator, "reason": choice["reason"],
            "alternatives": choice["alternatives"], "license": p.license, "seconds": seconds, "peak_ram_mb": peak,
            **info, "words": data.get("words", [])}


# ------------------------------------------------------------------------------ processo do motor
def _simulate(req: dict) -> dict:
    """Tom determinístico derivado do pedido: exercita o contrato sem modelo nenhum."""
    import numpy as np
    import soundfile as sf
    sr, seconds = 16000, round(min(max(len(req["text"]) / 15, 0.5), 30) / req["speed"], 2)
    hz = 200 + int(digest([req["text"], req["voice"], req["language"]])[:4], 16) % 600
    sf.write(req["out"], 0.2 * np.sin(2 * np.pi * hz * np.arange(int(sr * seconds)) / sr), sr, "PCM_16")
    return {"duration_s": seconds}


def _supertonic(req: dict) -> dict:
    stage = Path(req["out"]).parent
    cfg = config()
    real = cfg.models_dir
    cfg.data_dir = stage / "data"  # a narração nasce no estágio: nada em exports é tocado
    cfg.data_dir.mkdir()
    cfg.models_dir.symlink_to(real)
    core._heavy_held.set(True)  # o pai já segura a fila
    r = voices.narrate(req["text"], req["voice"], req["language"], req["speed"])
    os.replace(r["path"], req["out"])
    return {"duration_s": r["duration_s"], "words": r["words"]}


def _main(job: str) -> None:
    import resource
    req = json.loads(Path(job).read_text())
    result = {"simulator": _simulate, "supertonic": _supertonic}[req["provider"]](req)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    print("\n" + json.dumps({"ok": True, "peak_ram_mb": peak, **result}))


if __name__ == "__main__":
    _main(sys.argv[1])
