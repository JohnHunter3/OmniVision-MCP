# Solução de problemas

Comece por `omnivision doctor`. Log: `~/.local/share/omnivision/omnivision.log`.

| sintoma | causa / ação |
|---|---|
| "Dependência ausente" | instale `ffmpeg`/`whisper-cli` |
| "Modelo ... não instalado" | `omnivision models install <nome>` |
| "Fora dos diretórios autorizados" | ajuste `allowed_dirs` |
| análise sem transcrição, "Nenhuma fala detectada" | o VAD não achou voz; force com `run_operation transcribe {"force":true}` |
| GPU não usada | VRAM livre baixa (Blender, jogos); veja `omnivision status` |
| Codex encerra a chamada | confira `tool_timeout_sec = 900` |
| cliente não lista a ferramenta | reinicie o aplicativo |
| resultado estranho após atualização manual do código | `omnivision cache clean --all` |
| vídeo longo demora | use `start_time`/`end_time` ou modo `quick` |
