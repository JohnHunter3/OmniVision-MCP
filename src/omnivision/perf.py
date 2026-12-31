"""Recursos: monitoramento, modos de desempenho e medição de operações."""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import threading
import time

import psutil

from . import host
from .core import OmniError, cache_status, config, gpu_info, gpu_usable

# analysis: modo de análise; preview_h: lado maior da prévia; preset/crf: render final em CPU;
# nvenc: preset da GPU; iterations: ciclos de autocorreção.
MODES = {
    "economy": dict(analysis="quick", preview_h=640, preset="veryfast", crf=23, nvenc="p3", threads=2,
                    max_frames=6, iterations=1, samples=16),
    "quick": dict(analysis="quick", preview_h=640, preset="veryfast", crf=21, nvenc="p4", threads=4,
                  max_frames=8, iterations=1, samples=16),
    "standard": dict(analysis="standard", preview_h=960, preset="medium", crf=19, nvenc="p5", threads=4,
                     max_frames=12, iterations=2, samples=32),
    "deep": dict(analysis="deep", preview_h=960, preset="medium", crf=18, nvenc="p6", threads=6,
                 max_frames=16, iterations=3, samples=64),
    "professional": dict(analysis="deep", preview_h=1280, preset="slow", crf=16, nvenc="p7", threads=6,
                         max_frames=16, iterations=3, samples=128),
}


def mode(name: str = "") -> dict:
    name = name or config().performance_mode
    if name not in MODES:
        raise OmniError(f"Modo de desempenho inválido: {name}. Opções: {', '.join(MODES)}")
    return MODES[name] | {"name": name}


def gpu_temperature() -> int | None:
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        return round(float(r.stdout.split()[0]))
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def cpu_temperature() -> float | None:
    temps = psutil.sensors_temperatures() if hasattr(psutil, "sensors_temperatures") else {}
    for name in ("coretemp", "k10temp", "acpitz"):
        if temps.get(name):
            return round(max(t.current for t in temps[name]), 1)
    return None


def use_nvenc() -> bool:
    """GPU para codificar só com memória livre e temperatura dentro do limite."""
    temp = gpu_temperature() if gpu_usable() else None
    return temp is not None and temp <= config().max_gpu_temp_c


def system_status() -> dict:
    """CPU, RAM, VRAM, temperatura, disco, cache e limites atuais."""
    cfg = config()
    vm = psutil.virtual_memory()
    disk = shutil.disk_usage(cfg.data_dir)
    return {
        "cpu": {"cores": os.cpu_count(), "percent": psutil.cpu_percent(0.2),
                "load_1m": round(os.getloadavg()[0], 2), "temp_c": cpu_temperature()},
        "ram": {"total_mb": vm.total >> 20, "available_mb": host.ram_available_mb(),
                "swap_used_mb": psutil.swap_memory().used >> 20},
        "gpu": (gpu_info() or {}) | {"temp_c": gpu_temperature(), "usable_now": gpu_usable()},
        "disk": {"free_gb": round(disk.free / 1024**3, 1), "minimum_gb": cfg.min_free_disk_gb},
        "cache": cache_status(), "mode": mode(), "modes": list(MODES),
    }


def require_ram(mb: int, what: str) -> None:
    free = host.ram_available_mb()
    if free < mb:
        raise OmniError(f"{what}: memória insuficiente ({free} MB livres, precisa de ~{mb} MB). "
                        "Feche programas ou use o modo economy.")


class Meter:
    """Amostra o processo e seus filhos: pico de RAM, CPU média e VRAM adicional."""

    def __init__(self, vram: bool = False):
        self.peak_mb = self.vram_mb = 0.0
        self.seconds = self.cpu_seconds = 0.0
        self._vram, self._stop = vram, threading.Event()

    def _tree(self):
        me = psutil.Process()
        return [me, *me.children(recursive=True)]

    def _loop(self, base_vram: int) -> None:
        seen: dict[int, float] = {}
        start = {p.pid: sum(p.cpu_times()[:2]) for p in self._tree()}
        tick = 0
        while True:
            rss = 0
            for p in self._tree():
                with contextlib.suppress(psutil.Error):
                    rss += p.memory_info().rss
                    seen[p.pid] = sum(p.cpu_times()[:2]) - start.get(p.pid, 0.0)
            self.peak_mb = max(self.peak_mb, rss / 1e6)
            self.cpu_seconds = sum(seen.values())
            if self._vram and tick % 5 == 0 and (g := gpu_info()):
                self.vram_mb = max(self.vram_mb, g["vram_total_mb"] - g["vram_free_mb"] - base_vram)
            tick += 1
            if self._stop.wait(0.2):
                return

    def __enter__(self):
        g = gpu_info() if self._vram else None
        base = g["vram_total_mb"] - g["vram_free_mb"] if g else 0
        self._t0 = self.started = time.monotonic()
        self._thread = threading.Thread(target=self._loop, args=(base,), daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.seconds = time.monotonic() - self._t0
        self._stop.set()
        self._thread.join()

    def report(self) -> dict:
        out = {"seconds": round(self.seconds, 2), "peak_ram_mb": round(self.peak_mb),
               "cpu_percent_avg": round(100 * self.cpu_seconds / max(self.seconds, 0.01) / (os.cpu_count() or 1))}
        return out | ({"vram_extra_mb": round(self.vram_mb)} if self._vram else {})
