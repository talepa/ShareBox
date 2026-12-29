"""Streaming (Milestone 4): SSE relay for both formats, settled on normal end, cancel and error."""

import asyncio
import json

from conftest import grant_row, make_grant, settled, usage_rows
from sharebox.devtools.mock_provider import CALLS, MOCK, STREAM

SONNET = "claude-sonnet-4-5"


def anth(key):
    return {"x-api-key": key, "anthropic-version": "2023-06-01"}


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


def events(raw: str) -> list[dict | str]:
    out: list = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        data = "\n".join(line[5:].lstrip() for line in block.splitlines() if line.startswith("data:"))
        if data:
            out.append(data if data == "[DONE]" else json.loads(data))
    return out


def sonnet_cost(u: dict) -> int:
    uncached = u["input_tokens"] - u["cache_read_tokens"] - u["cache_write_tokens"]
    total = (uncached * 3_000_000 + u["cache_read_tokens"] * 300_000 + u["cache_write_tokens"] * 3_750_000
             + u["output_tokens"] * 15_000_000)
    return -(-total // 1_000_000)


async def test_anthropic_stream_is_relayed_and_settled_on_real_usage(gw):
    g = await make_grant()
    MOCK["cache_read"] = 500
    r = await gw.post("/v1/messages", headers=anth(g["key"]), json={
        "model": SONNET, "max_tokens": 1000, "stream": True, "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "no-transform" in r.headers["cache-control"]  # or compressing proxies buffer the stream
    types = [e["type"] for e in events(r.text)]
    assert types[0] == "message_start" and types[-1] == "message_stop"
    assert types.count("content_block_delta") == 5
    assert "event: message_start" in r.text  # event names pass through unchanged
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "ok" and u["output_tokens"] == 40 and u["cache_read_tokens"] == 500
    assert u["cost_micro"] == sonnet_cost(u)
    row = await grant_row(g["grant_id"])
    assert row["spent_micro"] == u["cost_micro"] and row["reserved_micro"] == 0


async def test_claude_code_style_request(gw):
    """Shaped like Claude Code's: ?beta=true, beta header, tools whose schemas have a "type" property, stream."""
    g = await make_grant()
    tools = [{"name": "Bash", "description": "run", "input_schema": {
        "type": "object", "properties": {"command": {"type": "string"}, "type": {"type": "string"}}}}]
    r = await gw.post("/v1/messages?beta=true", headers={**bearer(g["key"]), "anthropic-version": "2023-06-01",
                                                          "anthropic-beta": "claude-code-20250219"},
                      json={"model": SONNET, "max_tokens": 32000, "stream": True, "tools": tools,
                            "system": [{"type": "text", "text": "You are Claude Code."}],
                            "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]})
    assert r.status_code == 200, r.text
    assert events(r.text)[-1]["type"] == "message_stop"
    assert CALLS[0]["headers"]["anthropic-beta"] == "claude-code-20250219"


async def test_chat_stream_asks_for_usage_and_hides_the_extra_chunk(gw):
    g = await make_grant(providers=("openai",))
    r = await gw.post("/v1/chat/completions", headers=bearer(g["key"]), json={
        "model": "gpt-4.1", "stream": True, "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200
    assert CALLS[0]["body"]["stream_options"] == {"include_usage": True}
    evs = events(r.text)
    assert evs[-1] == "[DONE]"
    assert not any(isinstance(e, dict) and "usage" in e for e in evs)  # client didn't ask for it
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "ok" and u["output_tokens"] == 40 and u["input_tokens"] > 0
    # gpt-4.1: $2/M in, $8/M out
    assert u["cost_micro"] == -(-(u["input_tokens"] * 2_000_000 + 40 * 8_000_000) // 1_000_000)


async def test_chat_stream_keeps_the_usage_chunk_when_the_client_asked(gw):
    g = await make_grant(providers=("openai",))
    r = await gw.post("/v1/chat/completions", headers=bearer(g["key"]), json={
        "model": "gpt-4.1", "stream": True, "stream_options": {"include_usage": True},
        "messages": [{"role": "user", "content": "hi"}]})
    usage_chunks = [e for e in events(r.text) if isinstance(e, dict) and e.get("usage")]
    assert len(usage_chunks) == 1 and usage_chunks[0]["choices"] == []


async def test_chat_stream_to_anthropic_and_gemini(gw):
    g = await make_grant(providers=("anthropic", "google"))
    for model in (SONNET, "gemini-2.5-flash"):
        r = await gw.post("/v1/chat/completions", headers=bearer(g["key"]), json={
            "model": model, "stream": True, "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200 and events(r.text)[-1] == "[DONE]"
    rows = await usage_rows(g["grant_id"])
    assert [u["status"] for u in rows] == ["ok", "ok"]
    assert all(u["output_tokens"] == 40 for u in rows)


async def test_responses_stream(gw):
    g = await make_grant(providers=("openai",))
    r = await gw.post("/v1/responses", headers=bearer(g["key"]), json={"model": "gpt-5", "input": "hi", "stream": True})
    assert r.status_code == 200
    assert events(r.text)[-1]["type"] == "response.completed"
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "ok" and u["output_tokens"] == 40


async def test_cancelled_anthropic_stream_is_billed_for_what_was_used(gw):
    """Acceptance test 8: billed for actual usage so far, and the reservation released."""
    g = await make_grant()
    MOCK.update(stream_chunks=200, chunk_delay=0.02)
    async with gw.stream("POST", "/v1/messages", headers=anth(g["key"]), json={
            "model": SONNET, "max_tokens": 4000, "stream": True, "messages": [{"role": "user", "content": "hi"}]}) as r:
        assert r.status_code == 200
        seen = b""
        async for chunk in r.aiter_bytes():
            seen += chunk
            if seen.count(b'"content_block_delta"') >= 3:
                break  # the client hangs up here
    await settled(gw.gateway_app)
    assert not STREAM["finished"] and STREAM["deltas_sent"] < 200  # the provider stream was stopped
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "cancelled"
    assert u["input_tokens"] > 0 and 1 <= u["output_tokens"] < 4000
    assert 0 < u["cost_micro"] < u["estimate_micro"]
    assert u["cost_micro"] == sonnet_cost(u)
    row = await grant_row(g["grant_id"])
    assert row["reserved_micro"] == 0 and row["spent_micro"] == u["cost_micro"]


async def test_cancelled_chat_stream_reads_on_for_the_real_usage(gw):
    g = await make_grant(providers=("openai",))
    MOCK.update(stream_chunks=30, chunk_delay=0.01)
    async with gw.stream("POST", "/v1/chat/completions", headers=bearer(g["key"]), json={
            "model": "gpt-4.1", "stream": True, "messages": [{"role": "user", "content": "hi"}]}) as r:
        async for _ in r.aiter_bytes():
            break
    await settled(gw.gateway_app)
    assert STREAM["finished"]  # the gateway kept reading after the client left
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "cancelled" and u["output_tokens"] == 40  # exact, from the provider
    assert (await grant_row(g["grant_id"]))["reserved_micro"] == 0


async def test_broken_anthropic_stream_charges_usage_so_far(gw):
    g = await make_grant()
    MOCK["break_after"] = 2
    r = await gw.post("/v1/messages", headers=anth(g["key"]), json={
        "model": SONNET, "max_tokens": 4000, "stream": True, "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200
    assert [e["type"] for e in events(r.text)].count("content_block_delta") == 2
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "stream_error"
    assert u["output_tokens"] == 4  # 2 deltas x 4 bytes / 2.5 bytes per token, rounded up
    assert u["cost_micro"] == sonnet_cost(u) < u["estimate_micro"]
    assert (await grant_row(g["grant_id"]))["reserved_micro"] == 0


async def test_broken_chat_stream_without_usage_charges_the_estimate(gw):
    g = await make_grant(providers=("openai",))
    MOCK["break_after"] = 1
    await gw.post("/v1/chat/completions", headers=bearer(g["key"]), json={
        "model": "gpt-4.1", "stream": True, "messages": [{"role": "user", "content": "hi"}]})
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "stream_error" and u["cost_micro"] == u["estimate_micro"] > 0
    row = await grant_row(g["grant_id"])
    assert row["reserved_micro"] == 0 and row["spent_micro"] == u["estimate_micro"]


async def test_stream_that_ends_without_usage_charges_the_estimate(gw):
    g = await make_grant(providers=("openai",))
    MOCK["no_usage"] = True
    await gw.post("/v1/responses", headers=bearer(g["key"]), json={"model": "gpt-5", "input": "hi", "stream": True})
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "incomplete" and u["cost_micro"] == u["estimate_micro"]


async def test_provider_refusal_before_streaming_is_a_normal_error(gw):
    g = await make_grant()
    MOCK["status"] = 529
    MOCK["error_body"] = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    r = await gw.post("/v1/messages", headers=anth(g["key"]), json={
        "model": SONNET, "max_tokens": 100, "stream": True, "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 529
    assert r.json()["error"]["message"] == "Anthropic: Overloaded"
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "provider_error" and u["cost_micro"] == 0


async def test_twenty_parallel_streams_never_exceed_one_dollar(gw):
    g = await make_grant(budget_usd=1)
    MOCK.update(fill_output=True, chunk_delay=0.005)
    body = {"model": SONNET, "max_tokens": 4000, "stream": True, "messages": [{"role": "user", "content": "hi"}]}
    results = await asyncio.gather(*[gw.post("/v1/messages", json=body, headers=anth(g["key"])) for _ in range(20)])
    await settled(gw.gateway_app)
    row = await grant_row(g["grant_id"])
    rows = await usage_rows(g["grant_id"])
    assert row["spent_micro"] <= row["budget_micro"] and row["reserved_micro"] == 0
    assert sum(u["cost_micro"] for u in rows) == row["spent_micro"]
    assert [r.status_code for r in results].count(200) >= 15
