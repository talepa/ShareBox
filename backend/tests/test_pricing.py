import base64

from sharebox.gateway import estimate
from sharebox.gateway.usage import parse
from sharebox.pricing import Price, cost_micro, model_matches, worst_case_micro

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
