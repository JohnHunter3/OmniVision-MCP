"""Toda ferramenta publica as quatro anotações MCP, com os valores documentados em docs/MCP_ANNOTATIONS.md."""

import anyio

from test_mcp import _session

# (readOnly, destructive, idempotent, openWorld)
QUERY = (True, False, True, False)
EXPECTED = {
    **dict.fromkeys(["analyze_video", "get_metadata", "extract_frames", "get_timeline", "search_video", "inspect_moment",
                     "analyze_audio", "compare_videos", "list_operations", "get_capabilities"], QUERY),
    "transcribe": (False, False, True, False),
    "run_operation": (False, True, False, False),
    "produce_video": (False, False, False, False),
    "creative_memory": (False, True, False, False),
    "jobs": (False, True, False, False),
}
HINTS = ("read_only_hint", "destructive_hint", "idempotent_hint", "open_world_hint")


def test_every_tool_declares_the_four_annotations(isolated):
    async def run(s, _init):
        return (await s.list_tools()).tools

    tools = anyio.run(_session, run)
    assert {t.name for t in tools} == set(EXPECTED)
    for t in tools:
        values = tuple(getattr(t.annotations, h) for h in HINTS)
        assert all(type(v) is bool for v in values), t.name
        assert values == EXPECTED[t.name], t.name
        assert t.annotations.title, t.name
        wire = t.model_dump(mode="json", by_alias=True)["annotations"]
        assert {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"} <= set(wire), t.name
