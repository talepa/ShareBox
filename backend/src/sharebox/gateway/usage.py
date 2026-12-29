"""Real token usage, read from a provider's (non-streaming) response."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Usage:
    input_uncached: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0
    # The part of cache_write kept for the longer, dearer time. None: the provider didn't say.
    cache_write_long: int | None = 0
    # False: the provider may have billed cache writes without reporting them.
    writes_reported: bool = True

    @property
    def input_total(self) -> int:
        return self.input_uncached + self.cache_read + self.cache_write


def _int(d: dict | None, key: str) -> int:
    v = (d or {}).get(key)
    return v if isinstance(v, int) and v > 0 else 0


def _openai_input(total_in: int, details: object, output: int) -> Usage:
    """OpenAI's input count includes cached and cache-written tokens, broken down in `details`."""
    d = details if isinstance(details, dict) else {}
    cached = min(total_in, _int(d, "cached_tokens"))
    written = min(total_in - cached, _int(d, "cache_write_tokens"))
    split = d.get("cache_write_tokens_details")
    return Usage(
        input_uncached=total_in - cached - written,
        cache_read=cached,
        cache_write=written,
        output=output,
        cache_write_long=min(written, _int(split, "ttl_12h_tokens")) if isinstance(split, dict) else None,
        writes_reported="cache_write_tokens" in d,
    )


def parse(kind: str, data: object) -> Usage | None:
    """None when the response carries no usage (the estimate is charged instead)."""
    if not isinstance(data, dict) or not isinstance(data.get("usage"), dict):
        return None
    u = data["usage"]
    if kind == "messages":
        # Anthropic: input_tokens excludes cached tokens, which are reported separately.
        written = _int(u, "cache_creation_input_tokens")
        split = u.get("cache_creation")
        return Usage(
            input_uncached=_int(u, "input_tokens"),
            cache_read=_int(u, "cache_read_input_tokens"),
            cache_write=written,
            output=_int(u, "output_tokens"),
            cache_write_long=min(written, _int(split, "ephemeral_1h_input_tokens")) if isinstance(split, dict) else None,
        )
    if kind == "responses":
        return _openai_input(_int(u, "input_tokens"), u.get("input_tokens_details"), _int(u, "output_tokens"))
    # Chat completions (OpenAI, and the Anthropic / Gemini OpenAI-compatible endpoints):
    # prompt_tokens includes cached tokens; completion_tokens includes reasoning tokens.
    total_in = _int(u, "prompt_tokens")
    output = _int(u, "completion_tokens")
    # Some providers leave thinking tokens out of completion_tokens but count them in
    # total_tokens; they are billed as output, so charge any gap as output.
    gap = _int(u, "total_tokens") - total_in - output
    return _openai_input(total_in, u.get("prompt_tokens_details"), output + max(0, gap))
