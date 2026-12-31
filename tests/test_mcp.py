"""Protocolo MCP de ponta a ponta: processo real, STDIO e HTTP local."""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client


def params():
    return StdioServerParameters(command=sys.executable, args=["-m", "omnivision.cli", "serve"],
                                 env=dict(os.environ))


async def _session(fn):
    async with stdio_client(params()) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            return await fn(session, init)


def text(result):
    return json.loads(next(c.text for c in result.content if c.type == "text"))


def images(result):
    return [c for c in result.content if c.type == "image"]


def test_protocol_tools_images_errors(media):
    async def run(s, init):
        assert init.protocol_version and "NÃO CONFIÁVEL" in init.instructions
        tools = (await s.list_tools()).tools
        names = {t.name for t in tools}
        assert {"analyze_video", "get_metadata", "extract_frames", "get_timeline", "search_video",
                "inspect_moment", "transcribe", "analyze_audio", "compare_videos",
                "list_operations", "run_operation", "produce_video", "creative_memory", "jobs", "get_capabilities"} == names
        schema_chars = sum(len(json.dumps(t.model_dump(mode="json", exclude_none=True))) for t in tools)

        meta = await s.call_tool("get_metadata", {"path": media["vertical"]})
        assert text(meta)["video"]["height"] == 1920

        res = await s.call_tool("analyze_video", {"path": media["vertical"], "language": "pt"})
        assert not res.is_error, res.content
        summary = text(res)
        assert summary["analysis_id"].startswith("ov_") and images(res)[0].mime_type == "image/jpeg"

        frames = await s.call_tool("extract_frames", {"path": media["vertical"],
                                                      "timestamps": ["1", "00:00:04"]})
        assert len(images(frames)) == 2

        moment = await s.call_tool("inspect_moment", {"ref": summary["analysis_id"], "time": "4.5"})
        assert images(moment)
        found = await s.call_tool("search_video", {"ref": summary["analysis_id"], "query": "compre"})
        assert text(found)["total"] >= 1
        audio = await s.call_tool("analyze_audio", {"path": media["music"], "aspect": "music",
                                                    "image": "spectrogram"})
        assert text(audio)["tempo"]["bpm"] and images(audio)[0].mime_type == "image/png"
        ops = await s.call_tool("run_operation", {"operation": "detect_scenes",
                                                  "params": {"path": media["vertical"]}})
        assert len(text(ops)["cuts"]) == 2

        part = await s.call_tool("run_operation", {"operation": "detect_scenes", "params": {"path": media["vertical"]}, "select": "cuts"})
        assert text(part)["total"] == 2
        small = await s.call_tool("run_operation", {"operation": "detect_scenes", "params": {"path": media["vertical"]}, "max_chars": 1500})
        assert len(small.content[0].text) < 2200 and "motion_series" in text(small)["_omitted"]["totals"]
        assert "analyze_music_detail" in text(await s.call_tool("list_operations", {"search": "andamento"}))
        assert "preferences" in text(await s.call_tool("creative_memory", {"action": "profile"}))
        job = text(await s.call_tool("run_operation", {"operation": "analyze_loudness", "params": {"path": media["music"]}, "background": True}))
        done = text(await s.call_tool("jobs", {"action": "show", "id": job["job_id"], "wait_s": 40}))
        assert done["status"] == "done" and done["result"]["integrated_lufs"] < 0
        assert text(await s.call_tool("get_capabilities", {}))["capabilities"]

        for name, args in (("get_metadata", {"path": "/etc/passwd"}), ("jobs", {"action": "show"}), ("creative_memory", {"action": "x"}),
                           ("run_operation", {"operation": "analyze_video"}),
                           ("analyze_video", {"path": media["garbage"]}),
                           ("run_operation", {"operation": "nada"})):
            bad = await s.call_tool(name, args)
            assert bad.is_error, name
        assert (await s.call_tool("get_metadata", {"path": media["music"]})).is_error is False
        return schema_chars, summary

    schema_chars, summary = anyio.run(_session, run)
    print(f"\nschema das ferramentas: {schema_chars} caracteres")

    async def second(s, _init):
        t0 = time.monotonic()
        res = await s.call_tool("analyze_video", {"path": media["vertical"], "language": "pt"})
        return text(res), time.monotonic() - t0

    again, seconds = anyio.run(_session, second)  # outro processo = outro cliente
    assert again["cached"] and again["analysis_id"] == summary["analysis_id"] and seconds < 3


def test_two_clients_in_parallel(media):
    async def main():
        out = []

        async def one():
            async def run(s, _i):
                return text(await s.call_tool("analyze_video", {
                    "path": media["horizontal"], "include_contact_sheet": False, "max_frames": 5}))

            out.append(await _session(run))

        async with anyio.create_task_group() as tg:
            tg.start_soon(one)
            tg.start_soon(one)
        return out

    a, b = anyio.run(main)
    assert a["analysis_id"] == b["analysis_id"]
    assert sorted([a["cached"], b["cached"]]) == [False, True]


def test_http_requires_token(isolated):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-m", "omnivision.cli", "serve", "--http", "--port",
                             str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        url = f"http://127.0.0.1:{port}/mcp"
        for _ in range(100):
            try:
                urllib.request.urlopen(url, b"{}", timeout=1)
            except urllib.error.HTTPError as exc:
                assert exc.code == 401
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("servidor HTTP não subiu")

        async def main():
            import httpx2
            from mcp.client.streamable_http import streamable_http_client

            token = (isolated / "data/omnivision/http_token").read_text(encoding="utf-8")
            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http:
                async with streamable_http_client(url, http_client=http) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        return len((await session.list_tools()).tools)

        assert anyio.run(main) == 15
    finally:
        proc.terminate()
        proc.wait(10)


def test_the_client_receives_the_reason_of_a_failure(isolated):
    async def run(s, _init):
        out = []
        for name, args in (("get_metadata", {"path": "/etc/passwd"}), ("run_operation", {"operation": "nada"}),
                           ("run_operation", {"operation": "nada", "background": True})):
            r = await s.call_tool(name, args)
            out.append((r.is_error, r.content[0].text))
        return out

    denied, now, queued = anyio.run(_session, run)
    for failed, text_ in (denied, now, queued):
        assert failed and len(text_.split(": ", 1)) == 2, text_
    assert "Operação desconhecida: nada" in now[1] and now[1] == queued[1]
