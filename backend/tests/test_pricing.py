import base64
import json

from sharebox.gateway import estimate
from sharebox.gateway.usage import parse
from sharebox.pricing import SEED_FILE, Price, cost_micro, model_matches, parse_seed, worst_case_micro

SONNET = Price("anthropic", "claude-sonnet-4-5", 3_000_000, 15_000_000, 300_000, 3_750_000, 200_000, 6_000_000, 22_500_000)


def test_model_matching():
    assert model_matches("claude-sonnet-4-5", "claude-sonnet-4-5")
    assert model_matches("claude-sonnet-4-5", "claude-sonnet-4-5-20250929")
    assert model_matches("gpt-4o", "gpt-4o-2024-08-06")
    assert model_matches("gemini-1.5-pro", "gemini-1.5-pro-002")
    assert not model_matches("gpt-4o", "gpt-4o-mini")
    assert not model_matches("claude-sonnet-4", "claude-sonnet-4-5")
    assert model_matches("gpt-5*", "gpt-5-mini")
    assert not model_matches("gpt-5*", "gpt-4.1")


def test_cost_and_long_context_rate():
    # 1M uncached input + 1M output at standard rates: $3 + $15.
    assert cost_micro(SONNET, input_uncached=1000, cache_read=0, cache_write=0, output=1000) == 18_000
    # Above 200k input tokens the long rates apply to the whole request (cache rates scale too).
    big = cost_micro(SONNET, input_uncached=250_000, cache_read=0, cache_write=0, output=1000)
    assert big == 250_000 * 6 + 1000 * 22.5
    assert SONNET.for_input(300_000).cache_read_per_m == 600_000
    # Worst case prices input at the cache-write rate, the dearest input rate.
    assert worst_case_micro(SONNET, input_tokens=1000, max_output=1000) == 3750 + 15_000


def test_estimate_overcounts_text_and_caps_images():
    text = "word " * 2000  # ~2000 real tokens
    body = {"model": "m", "messages": [{"role": "user", "content": text}]}
    assert estimate.input_tokens(body) > 3000
    image = base64.b64encode(b"\x89PNG" * 300_000).decode()
    with_image = {"messages": [{"role": "user", "content": [{"type": "image", "source": {"type": "base64", "data": image}}]}]}
    assert estimate.input_tokens(with_image) < 3000


def test_estimate_handles_tool_schemas_with_a_property_named_type():
    # Found with Claude Code: tool input schemas have properties literally called "type".
    tools = [{"name": "t", "input_schema": {"type": "object", "properties": {"type": {"type": "string", "enum": ["a"]}}}}]
    assert estimate.input_tokens({"tools": tools, "messages": []}) > 0


def test_output_cap_helpers():
    body = {"max_tokens": 100}
    assert estimate.output_cap(body, "chat:openai") == 100
    estimate.set_output_cap(body, "chat:openai", 50)
    assert body == {"max_tokens": 50}
    empty: dict = {}
    estimate.set_output_cap(empty, "chat:openai", 10)
    assert empty == {"max_completion_tokens": 10}
    assert estimate.thinking_floor({"thinking": {"type": "enabled", "budget_tokens": 2000}}) == 2001


def test_usage_parsing():
    u = parse("chat:google", {"usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 150}})
    assert u.output == 50  # hidden thinking tokens counted as output
    r = parse("responses", {"usage": {"input_tokens": 100, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 60}}})
    assert (r.input_uncached, r.cache_read, r.output) == (40, 60, 5)
    assert parse("messages", {"content": []}) is None


def test_long_kept_cache_writes_cost_more():
    p = Price("anthropic", "m", 2_000_000, 10_000_000, 200_000, 2_500_000, cache_write_long_per_m=4_000_000)
    assert cost_micro(p, input_uncached=0, cache_read=0, cache_write=1000, cache_write_long=400, output=0) == 600 * 2.5 + 400 * 4
    assert worst_case_micro(p, input_tokens=1000, max_output=0) == 2500
    assert worst_case_micro(p, input_tokens=1000, max_output=0, long_cache=True) == 4000
    one_hour = {"system": [{"type": "text", "text": "x", "cache_control": {"type": "ephemeral", "ttl": "1h"}}]}
    assert estimate.long_cache(one_hour) and estimate.long_cache({"prompt_cache_options": {"ttl": "12h"}})
    assert not estimate.long_cache({"messages": [{"cache_control": {"type": "ephemeral", "ttl": "5m"}}]})


def test_cache_writes_are_read_from_usage():
    a = parse("messages", {"usage": {"input_tokens": 5, "output_tokens": 1, "cache_creation_input_tokens": 100,
                                     "cache_creation": {"ephemeral_5m_input_tokens": 30, "ephemeral_1h_input_tokens": 70}}})
    assert (a.input_uncached, a.cache_write, a.cache_write_long) == (5, 100, 70)
    o = parse("responses", {"usage": {"input_tokens": 100, "output_tokens": 1, "input_tokens_details": {
        "cached_tokens": 20, "cache_write_tokens": 50, "cache_write_tokens_details": {"ttl_30m_tokens": 40, "ttl_12h_tokens": 10}}}})
    assert (o.input_uncached, o.cache_read, o.cache_write, o.cache_write_long, o.input_total) == (30, 20, 50, 10, 100)
    assert o.writes_reported and not parse("chat:openai", {"usage": {"prompt_tokens": 9}}).writes_reported


def test_the_shipped_price_list_is_sane():
    data = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    rows = parse_seed(data)
    names = [(r["provider"], r["model"]) for r in rows]
    assert len(names) == len(set(names)) and {p for p, _ in names} == {"openai", "anthropic", "google"}
    assert not set(names) & {(r["provider"], r["model"]) for r in data["removed"]}
    for r in rows:
        assert 0 < (r["cache_read_per_m"] or 1) <= r["input_per_m"] < r["output_per_m"], r
        assert r["input_per_m"] <= (r["cache_write_per_m"] or r["input_per_m"]) <= (r["cache_write_long_per_m"] or 10**12), r


def test_disguised_content_is_counted_in_full():
    blob = "A" * 30_000  # looks like base64, but it's text
    full = 30_000 / 2.5
    for body in (
        {"messages": [{"role": "user", "content": blob}]},
        {"messages": [{"role": "user", "content": [{"type": "document", "source": {"type": "text", "data": blob}}]}]},
        {"messages": [{"role": "assistant", "content": [{"type": "tool_use", "input": {"type": "image", "x": blob}}]}]},
        {"messages": [{"role": "assistant", "content": [{"type": "tool_use", "input": {"model": blob}}]}]},
        {"tools": [{"name": "t", "input_schema": {"type": "image", "description": blob}}]},
        {"messages": [{"role": "user", "content": [{"type": "document", "source": {
            "type": "base64", "media_type": "application/pdf", "data": blob}}]}]},
    ):
        assert estimate.input_tokens(body) >= full, body.keys()
    assert estimate.input_tokens({"messages": [{"role": "user", "content": "\ud800"}]}) > 0  # odd unicode is fine
