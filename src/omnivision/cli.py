"""CLI independente de IA."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__, host
from .core import OmniError, cache_clean, cache_status, config, gpu_info

ROOT = Path(__file__).resolve().parents[2]


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _first_line(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.splitlines()[0] if out else ""


FILTERS = {"ass": "legendas", "rubberband": "mudar tom e velocidade do áudio", "zscale": "vídeo HDR"}


def missing_filters(listing: str) -> list[str]:
    """Funções que o ffmpeg instalado não oferece, a partir da saída de `ffmpeg -filters`."""
    have = {parts[1] for line in listing.splitlines() if len(parts := line.split()) > 2}
    return [f"{use} ({name})" for name, use in FILTERS.items() if name not in have]


def doctor() -> int:
    from . import models
    from .integrations import providers

    ok = True
    print(f"OmniVision Unified {__version__}")
    for name, required in (("ffmpeg", True), ("ffprobe", True), ("whisper-cli", True),
                           ("nvidia-smi", False), ("ollama", False), ("gh", False), ("claude", False),
                           ("codex", False), ("blender", False), ("melt", False)):
        found = host.find_program(name)
        ok &= bool(found) or not required
        print(f"  [{'ok' if found else 'FALTA' if required else '--'}] {name}: {found or 'não encontrado'}")
        if required and not found:
            print(f"        correção: {host.install_hint(name)}")
    print(f"  Python {sys.version.split()[0]} (mínimo 3.13)")
    if ffmpeg := host.find_program("ffmpeg"):
        version = _first_line([ffmpeg, "-version"])
        print(f"  {version.split(' Copyright')[0]}")
        listing = lambda what: subprocess.run([ffmpeg, "-hide_banner", what], capture_output=True, text=True, encoding="utf-8",
                                              errors="replace", timeout=20).stdout
        encoders = listing("-encoders")
        if gaps := missing_filters(listing("-filters")):
            ok = False
            print(f"  [FALTA] este ffmpeg não tem: {', '.join(gaps)}\n        correção: {host.install_hint('ffmpeg')}")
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
    print(f"  RAM disponível: {host.ram_available_mb()} MB")
    for m in models.status():
        print(f"  [{'ok' if m['installed'] else '--'}] modelo {m['name']} ({m['license']}, {m['size_mb']} MB)")
    if missing := [m["name"] for m in models.status() if not m["installed"] and m["group"] in ("core", "asr")]:
        print(f"  indisponível sem estes modelos. Correção: omnivision models install {' '.join(missing)}")
    print(f"  cache: {cache_status()}")
    for client, cmd in (("Claude Code", ["claude", "mcp", "get", "omnivision"]),
                        ("Codex", ["codex", "mcp", "get", "omnivision"])):
        if shutil.which(cmd[0]):
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            print(f"  integração {client}: {'registrado' if r.returncode == 0 else 'não registrado'}")
    desk = host.user_config("Claude") / "claude_desktop_config.json"
    if desk.is_file():
        has = "omnivision" in json.loads(desk.read_text(encoding="utf-8")).get("mcpServers", {})
        print(f"  integração Claude Desktop: {'registrado' if has else 'não registrado'}")
    print(f"  provedores externos ativos: {[p['name'] for p in providers() if p['enabled']]}")
    return 0 if ok else 1


LABELS = {"video": "Análise de vídeo", "speech": "Transcrição", "ocr": "Leitura de texto na tela", "objects": "Objetos",
          "music": "Análise musical", "semantic_search": "Busca semântica", "people": "Rostos e pose", "segmentation": "Recorte do assunto",
          "stems": "Separação de fontes", "narration": "Narração", "design": "Peças gráficas", "blender": "Blender", "remotion": "Remotion",
          "natron": "Natron"}


def report_lines() -> list[str]:
    """Um relatório só: função, estado, motivo e próxima ação."""
    from . import capabilities
    data = capabilities.get_capabilities(details=True)
    caps, lines = data["capabilities"], [f"OmniVision Unified {__version__}"]
    for area in ("analysis", "creation"):
        for key, value in caps[area].items():
            if key not in LABELS or (area, key) == ("creation", "music"):
                continue
            state, reason = (value, "") if isinstance(value, str) else (value["status"], value["reason"])
            mark = "ok " if state in ("working", "available") else "-- "
            lines.append(f"  [{mark}] {LABELS[key]}: {'testado' if state == 'working' else 'instalado, não testado' if state == 'available' else reason}")
    operations = data["operations"]
    lines.append("  [ok ] Gêneros e MIDI: incluídos no OmniVision")
    studio = operations["create_music_project"]
    if studio["status"] in ("unavailable", "failed"):
        lines.append(f"  [-- ] Criação musical via SONORA/REAPER: {studio['fix']}")
    else:
        linked = operations["inspect_reaper"]["status"] == "working"
        lines.append(f"  [ok ] Criação musical via SONORA/REAPER: {'integração testada (abrir um projeto); criar, mixar e renderizar não testados' if linked else 'instalada, não testada (omnivision capabilities --test)'}")
    lines += [f"  aviso: {w}" for w in data.get("warnings", [])]
    return lines


def _yes(question: str, assume_yes: bool) -> bool:
    return assume_yes or sys.stdin.isatty() and input(f"{question} [s/N] ").strip().lower() in ("s", "y", "sim", "yes")


def install_programs(assume_yes: bool) -> None:
    """FFmpeg e Whisper. Usa o gerenciador de pacotes que não pede senha (winget, brew); no Linux, mostra o comando."""
    from . import models
    for name, use in (("ffmpeg", "obrigatório"), ("whisper-cli", "transcrição")):
        if host.find_program(name):
            continue
        if name == "whisper-cli" and models.whisper_package():
            if _yes(f"Falta {name} ({use}). Baixar o pacote oficial do whisper.cpp?", assume_yes):
                print(f"  {models.install_whisper(print)}")
            continue
        command = host.install_command(name)
        if command and _yes(f"Falta {name} ({use}). Rodar '{' '.join(command)}'?", False):
            subprocess.run(command)  # visível no terminal: os termos do instalador são aceitos pela pessoa
        elif not host.find_program(name):
            print(f"Falta {name} ({use}). Instale com: {host.install_hint(name)}")


def setup(assume_yes: bool) -> int:
    """Primeira execução e atualização: mostra o que já funciona, o que falta baixar e quanto ocupa; baixa só com confirmação."""
    from . import models
    install_programs(assume_yes)
    print("\n".join(report_lines()))
    want = [m for m in models.status() if not m["installed"]]
    if not want:
        print("\nTodos os modelos do catálogo já estão instalados. Nada a baixar.")
        return 0
    size, free = sum(m["size_mb"] for m in want) / 1024, shutil.disk_usage(config().data_dir).free / 1024**3
    print(f"\nModelos ausentes ({len(want)}, cerca de {size:.1f} GB; livres: {free:.1f} GB em {config().data_dir}):")
    for m in want:
        print(f"  {m['name']:18} {m['size_mb']:>4} MB  {m['license']:12} {m['use']}")
    if free - size < config().min_free_disk_gb:
        print(f"Espaço insuficiente: é preciso manter {config().min_free_disk_gb} GB livres. Nada foi baixado.")
        return 1
    if not assume_yes:
        if not sys.stdin.isatty() or input("Baixar agora? [s/N] ").strip().lower() not in ("s", "y", "sim", "yes"):
            print("Nada foi baixado. Rode 'omnivision setup --yes' quando quiser; o resto continua funcionando.")
            return 0
    failed = []
    for m in want:  # um que falha não desfaz os que já chegaram; rodar de novo baixa só o que falta
        try:
            models.install(m["name"], print)
        except (OmniError, OSError) as exc:
            failed.append(m["name"])
            print(f"  falhou {m['name']}: {exc}")
    print("\n".join(report_lines()))
    if failed:
        print(f"\nNão baixados: {', '.join(failed)}. Rode 'omnivision setup' de novo para retomar.")
    return 1 if failed else 0


# versões que funcionaram juntas aqui; o sufixo +cpu só existe no índice do PyTorch
DEMUCS = ("torch==2.16.0+cpu", "torchaudio==2.11.1+cpu", "torchcodec==1.0.0+cpu", "demucs==4.1.0", "soundfile==0.14.0", "numpy==2.5.5")


def install_demucs() -> None:
    venv = config().data_dir / "demucs-venv"
    uv = shutil.which("uv") or sys.exit("uv não encontrado")
    subprocess.run([uv, "venv", "--python", "3.13", str(venv)], check=True)
    subprocess.run([uv, "pip", "install", "--python", str(host.venv_python(venv)), "--index-strategy",
                    "unsafe-best-match", "--extra-index-url", "https://download.pytorch.org/whl/cpu",
                    *DEMUCS], check=True)
    # os pesos entram aqui, no comando explícito, e não na primeira separação
    subprocess.run([str(host.venv_python(venv)), "-c", "from demucs.pretrained import get_model; get_model('htdemucs')"], check=True)


def main(argv: list[str] | None = None) -> int:
    host.utf8_output()
    ap = argparse.ArgumentParser(prog="omnivision", description="OmniVision Unified: análise, música e edição audiovisual locais (MCP).")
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
    add("setup", "mostra o que funciona e, com confirmação, baixa os modelos que faltam").add_argument("--yes", action="store_true")
    add("demo", "cria um vídeo curto, analisa e confere o resultado (sem rede nem GPU)")
    up = add("update", "atualiza para a última versão publicada, com autoteste e volta automática se falhar")
    up.add_argument("--check", action="store_true", help="só mostra se há versão nova")
    up.add_argument("--yes", action="store_true", help="não pergunta antes de aplicar")
    add("version", "mostra a versão")
    add("worker", "executa a fila de tarefas até esvaziar (uso interno)")
    j = add("jobs", "lista, acompanha, cancela ou retoma tarefas")
    j.add_argument("action", nargs="?", default="list", choices=["list", "show", "cancel", "resume"])
    j.add_argument("id", nargs="?", default="")
    cp = add("capabilities", "o que funciona nesta máquina")
    cp.add_argument("--test", action="store_true", help="testa cada integração de verdade")
    cp.add_argument("--details", action="store_true", help="mostra cada operação musical")
    add("plugins", "plugins de áudio e programas encontrados")
    add("backup", "copia memória, estilos, acervo e configuração")
    rs = add("restore", "restaura um backup (sem nome: lista os disponíveis)")
    rs.add_argument("name", nargs="?", default="")
    rb = add("rollback", "volta para a versão anterior instalada")
    rb.add_argument("version", nargs="?", default="")
    add("selftest", "confere se esta versão abre os bancos e o servidor MCP")
    cl = add("clients", "registra o OmniVision nos agentes de IA instalados")
    cl.add_argument("--remove", action="store_true")
    ins = add("install", "instala ou completa a instalação")
    ins.add_argument("--wheel", default="", help="pacote .whl local; sem ele, baixa a última versão publicada")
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
        elif cmd == "setup":
            return setup(args.yes)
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
                        "ram_available_mb": host.ram_available_mb(),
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
            _print(cap.get_capabilities(details=args.details))
        elif cmd == "plugins":
            from . import capabilities as cap
            _print({"programs": cap.list_integrations(), "audio_plugins": cap.list_plugins()})
        elif cmd == "backup":
            from .store import backup
            _print(backup())
        elif cmd == "restore":
            from .store import list_backups, restore
            _print(restore(args.name) if args.name else {"backups": list_backups()})
        elif cmd == "selftest":
            from .installer import selftest
            _print(selftest())
        elif cmd == "rollback":
            from .installer import rollback
            _print(rollback(args.version))
        elif cmd == "clients":
            from . import clients
            clients.apply(args.remove)
        elif cmd == "install" and (args.wheel or not (ROOT / "scripts").is_dir()):
            from . import clients, installer
            _print(installer.install(Path(args.wheel).resolve()) if args.wheel else installer.update(first=True))
            if not args.no_clients:
                clients.apply()
            print("Falta um passo: omnivision setup  (mostra o que falta e baixa os modelos)")
        elif cmd in ("update", "uninstall") and not (ROOT / "scripts").is_dir():
            from . import installer
            if not installer.current():
                raise OmniError("Esta cópia veio do uv tool ou do pipx: use o próprio gerenciador, ou 'omnivision install' para a "
                                "instalação com autoteste e volta de versão.")
            _print(installer.update(args.check) if cmd == "update" else installer.uninstall())
        elif cmd in ("repair", "benchmark") and not (ROOT / "scripts").is_dir():
            raise OmniError(f"'{cmd}' só existe no repositório de desenvolvimento. Aqui, 'omnivision install' refaz a instalação.")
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
