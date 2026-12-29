"""CLI independente de IA."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .core import OmniError, cache_clean, cache_status, config, gpu_info, ram_available_mb

ROOT = Path(__file__).resolve().parents[2]


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


FIX = {"ffmpeg": "sudo pacman -S ffmpeg  |  sudo apt install ffmpeg", "ffprobe": "vem com o ffmpeg",
       "whisper-cli": "Arch: yay -S whisper.cpp  |  compile https://github.com/ggml-org/whisper.cpp (sem ele não há transcrição)"}


def _first_line(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.splitlines()[0] if out else ""


def doctor() -> int:
    from . import models
    from .integrations import providers

    ok = True
    print(f"OmniVision {__version__}")
    for name, required in (("ffmpeg", True), ("ffprobe", True), ("whisper-cli", True),
                           ("nvidia-smi", False), ("ollama", False), ("gh", False), ("claude", False),
                           ("codex", False), ("blender", False), ("melt", False)):
        found = shutil.which(name)
        ok &= bool(found) or not required
        print(f"  [{'ok' if found else 'FALTA' if required else '--'}] {name}: {found or 'não encontrado'}")
        if required and not found:
            print(f"        correção: {FIX[name]}")
    print(f"  Python {sys.version.split()[0]} (mínimo 3.13)")
    if shutil.which("ffmpeg"):
        version = _first_line(["ffmpeg", "-version"])
        print(f"  {version.split(' Copyright')[0]}")
        encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=20).stdout
        print(f"  NVENC no ffmpeg: {'sim' if 'h264_nvenc' in encoders else 'não (render usa CPU)'}")
    free = shutil.disk_usage(config().data_dir).free / 1024**3
    print(f"  disco livre: {free:.1f} GB (mínimo para gravar: {config().min_free_disk_gb} GB)")
    for mod in ("mcp", "cv2", "onnxruntime", "rapidocr", "librosa", "sherpa_onnx"):
        try:
            __import__(mod)
            print(f"  [ok] python: {mod}")
        except ImportError as exc:
            ok = False
            print(f"  [FALTA] python: {mod} ({exc})")
    gpu = gpu_info()
    print(f"  GPU: {gpu or 'nenhuma NVIDIA'}")
    print(f"  RAM disponível: {ram_available_mb()} MB")
    for m in models.status():
        print(f"  [{'ok' if m['installed'] else '--'}] modelo {m['name']} ({m['license']}, {m['size_mb']} MB)")
    if missing := [m["name"] for m in models.status() if not m["installed"] and m["group"] in ("core", "asr")]:
        print(f"  indisponível sem estes modelos. Correção: omnivision models install {' '.join(missing)}")
    print(f"  cache: {cache_status()}")
    for client, cmd in (("Claude Code", ["claude", "mcp", "get", "omnivision"]),
                        ("Codex", ["codex", "mcp", "get", "omnivision"])):
        if shutil.which(cmd[0]):
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            print(f"  integração {client}: {'registrado' if r.returncode == 0 else 'não registrado'}")
    desk = Path.home() / ".config/Claude/claude_desktop_config.json"
    if desk.is_file():
        has = "omnivision" in json.loads(desk.read_text()).get("mcpServers", {})
        print(f"  integração Claude Desktop: {'registrado' if has else 'não registrado'}")
    print(f"  provedores externos ativos: {[p['name'] for p in providers() if p['enabled']]}")
    return 0 if ok else 1


def install_demucs() -> None:
    venv = config().data_dir / "demucs-venv"
    uv = shutil.which("uv") or sys.exit("uv não encontrado")
    subprocess.run([uv, "venv", "--python", "3.13", str(venv)], check=True)
    subprocess.run([uv, "pip", "install", "--python", str(venv / "bin/python"), "--index-strategy",
                    "unsafe-best-match", "--extra-index-url", "https://download.pytorch.org/whl/cpu",
                    "torch", "torchaudio", "demucs", "soundfile", "torchcodec"], check=True)
    # os pesos entram aqui, no comando explícito, e não na primeira separação
    subprocess.run([str(venv / "bin/python"), "-c", "from demucs.pretrained import get_model; get_model('htdemucs')"], check=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="omnivision", description="Inteligência audiovisual local (MCP).")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, help_, *files):
        p = sub.add_parser(name, help=help_)
        for f in files:
            p.add_argument(f)
        return p

    add("doctor", "verifica dependências, modelos e integrações")
    add("status", "resumo de cache, modelos e recursos")
    a = add("analyze", "análise completa", "file")
    a.add_argument("--mode", default="auto", choices=["auto", "quick", "standard", "deep", "forensic"])
    a.add_argument("--request", default="")
    a.add_argument("--start")
    a.add_argument("--end")
    a.add_argument("--full", action="store_true", help="JSON completo em vez do resumo")
    add("metadata", "metadados técnicos", "file")
    f = add("frames", "extrai quadros / mosaico", "file")
    f.add_argument("--count", type=int, default=12)
    f.add_argument("--time", action="append")
    t = add("transcribe", "transcreve fala", "file")
    t.add_argument("--language")
    t.add_argument("--export", choices=["srt", "vtt", "txt", "json"])
    add("audio", "análise técnica de áudio", "file")
    m = add("music", "BPM, tom, acordes e estrutura", "file")
    m.add_argument("--reaper", action="store_true", help="exporta marcadores/MIDI")
    i = add("inspect", "o que acontece num instante", "file")
    i.add_argument("--time", required=True)
    s = add("search", "busca na linha do tempo", "file", "query")
    c = add("compare", "compara arquivos")
    c.add_argument("files", nargs="+")
    r = add("run", "executa qualquer operação (ver 'ops')", "operation")
    r.add_argument("params", nargs="?", default="{}", help="JSON")
    o = add("ops", "lista operações")
    o.add_argument("group", nargs="?", default="")
    k = add("cache", "status ou limpeza do cache")
    k.add_argument("action", choices=["status", "clean"])
    k.add_argument("--all", action="store_true")
    md = add("models", "lista ou instala modelos")
    md.add_argument("action", choices=["list", "install"])
    md.add_argument("names", nargs="*", help="nome(s), 'all' ou 'demucs'")
    add("benchmark", "benchmark reproduzível com mídia sintética")
    add("demo", "cria um vídeo curto, analisa e confere o resultado (sem rede nem GPU)")
    up = add("update", "atualiza a instalação (git pull + dependências + testes), com volta automática se falhar")
    up.add_argument("--yes", action="store_true", help="não pergunta antes de aplicar")
    add("version", "mostra a versão")
    add("worker", "executa a fila de tarefas até esvaziar (uso interno)")
    j = add("jobs", "lista, acompanha, cancela ou retoma tarefas")
    j.add_argument("action", nargs="?", default="list", choices=["list", "show", "cancel", "resume"])
    j.add_argument("id", nargs="?", default="")
    cp = add("capabilities", "o que funciona nesta máquina")
    cp.add_argument("--test", action="store_true", help="testa cada integração de verdade")
    add("plugins", "plugins de áudio e programas encontrados")
    add("backup", "copia memória, estilos, acervo e configuração")
    rs = add("restore", "restaura um backup (sem nome: lista os disponíveis)")
    rs.add_argument("name", nargs="?", default="")
    ins = add("install", "instala ou completa a instalação")
    ins.add_argument("--no-clients", action="store_true")
    ins.add_argument("--no-models", action="store_true")
    add("repair", "reinstala dependências e confere banco, modelos e integrações")
    un = add("uninstall", "remove integrações e executável (memória e projetos ficam)")
    un.add_argument("--no-clients", action="store_true", help="não mexe nas configurações dos clientes")
    un.add_argument("--yes", action="store_true", help="com --purge, não pergunta")
    un.add_argument("--purge", action="store_true", help="pergunta antes de apagar também os dados")
    sv = add("serve", "inicia o servidor MCP")
    sv.add_argument("--http", action="store_true", help="Streamable HTTP em localhost com token")
    sv.add_argument("--port", type=int, default=8765)
    db = add("dashboard", "abre o painel web local (opcional)")
    db.add_argument("--port", type=int, default=8766)
    db.add_argument("--no-browser", action="store_true", help="só mostra o endereço")
    del s
    args = ap.parse_args(argv)

    try:
        cmd = args.cmd
        if cmd == "serve":
            from .server import serve
            serve("http" if args.http else "stdio", args.port)
        elif cmd == "dashboard":
            from .dashboard import serve as panel
            return panel(args.port, not args.no_browser)
        elif cmd == "doctor":
            return doctor()
        elif cmd == "demo":
            from .demo import demo
            r = demo()
            _print(r)
            return 0 if r["ok"] else 1
        elif cmd in ("status", "cache"):
            from . import models
            if cmd == "cache" and args.action == "clean":
                _print(cache_clean(args.all))
            elif cmd == "cache":
                _print(cache_status())
            else:
                _print({"version": __version__, "cache": cache_status(), "gpu": gpu_info(),
                        "ram_available_mb": ram_available_mb(),
                        "models": {x["name"]: x["installed"] for x in models.status()}})
        elif cmd == "models":
            from . import models
            if args.action == "list":
                _print(models.status())
            else:
                names = args.names or ["all"]
                if names == ["all"]:
                    names = list(models.CATALOG)
                for n in names:
                    if n == "demucs":
                        install_demucs()
                    else:
                        print(models.install(n, print))
        elif cmd == "version":
            print(__version__)
        elif cmd == "worker":
            from .jobs import work
            work()
        elif cmd == "jobs":
            from . import jobs
            if args.action != "list" and not args.id:
                raise OmniError("Informe o id da tarefa ou do fluxo.")
            _print({"list": jobs.list_jobs, "show": lambda: jobs.get_job(args.id), "cancel": lambda: jobs.cancel_job(args.id),
                    "resume": lambda: jobs.resume_job(args.id)}[args.action]())
        elif cmd == "capabilities":
            from . import capabilities as cap
            if args.test:
                r = cap.run_diagnostics()
                _print(r)
                return 0 if r["ok"] else 1
            _print(cap.get_capabilities())
        elif cmd == "plugins":
            from . import capabilities as cap
            _print({"programs": cap.list_integrations(), "audio_plugins": cap.list_plugins()})
        elif cmd == "backup":
            from .store import backup
            _print(backup())
        elif cmd == "restore":
            from .store import list_backups, restore
            _print(restore(args.name) if args.name else {"backups": list_backups()})
        elif cmd in ("install", "repair", "uninstall", "benchmark", "update") and not (ROOT / "scripts").is_dir():
            raise OmniError(f"'{cmd}' só existe na instalação a partir do repositório. Instalação por pacote: use o "
                            "próprio gerenciador (uv tool upgrade / uninstall, ou pipx upgrade / uninstall).")
        elif cmd in ("install", "repair", "uninstall"):
            script = "uninstall.sh" if cmd == "uninstall" else "install.sh"
            flags = [f"--{k.replace('_', '-')}" for k in ("no_clients", "no_models", "purge", "yes") if getattr(args, k, False)]
            code = subprocess.call(["bash", str(ROOT / "scripts" / script), *(["--no-clients", "--no-models"] if cmd == "repair" else flags)])
            if cmd == "repair" and not code:
                from .capabilities import run_diagnostics
                _print(run_diagnostics())
            return code
        elif cmd == "benchmark":
            return subprocess.call([sys.executable, str(ROOT / "benchmarks/benchmark.py")])
        elif cmd == "update":
            return subprocess.call(["bash", str(ROOT / "scripts/update.sh"), *(["--yes"] if args.yes else [])])
        else:
            from . import ops
            if cmd == "analyze":
                from . import analyze as az
                d = az.analyze(args.file, args.mode, args.request, args.start, args.end)
                _print(d if args.full else az.summarize(d) | {"cached": d["cached"]})
            elif cmd == "metadata":
                _print(ops.run("get_metadata", {"path": args.file}))
            elif cmd == "frames":
                from . import video
                from .media import extract_frame, parse_time
                if args.time:
                    _print([extract_frame(args.file, parse_time(x), 1920) for x in args.time])
                else:
                    _print(video.contact_sheet(args.file, video.sample_times(args.file, args.count)))
            elif cmd == "transcribe":
                if args.export:
                    _print(ops.run("generate_subtitles", {"path": args.file, "fmt": args.export,
                                                          "language": args.language}))
                else:
                    r = ops.run("transcribe", {"path": args.file, "language": args.language})
                    for seg in r["segments"]:
                        print(f"[{seg['start']:8.2f} - {seg['end']:8.2f}] {seg['text']}")
                    print(r.get("note") or f"idioma: {r['language']}", file=sys.stderr)
            elif cmd == "audio":
                res = ops.run("analyze_audio", {"path": args.file})
                res.pop("rms_series_db", None)
                _print(res)
            elif cmd == "music":
                if args.reaper:
                    _print(ops.run("export_reaper", {"path": args.file}))
                else:
                    res = ops.run("analyze_music", {"path": args.file})
                    for key in ("intensity", "beats_s", "downbeats_s"):
                        res.pop(key, None)
                    _print(res)
            elif cmd == "inspect":
                from . import analyze as az
                _print(az.inspect_moment(args.file, args.time))
            elif cmd == "search":
                from . import analyze as az
                _print(az.search(args.file, args.query))
            elif cmd == "compare":
                _print(ops.run("compare_videos", {"paths": args.files}))
            elif cmd == "run":
                _print(ops.run(args.operation, json.loads(args.params)))
            elif cmd == "ops":
                _print(ops.describe(args.group))
    except OmniError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(f"erro: JSON inválido ({exc})", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrompido", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
