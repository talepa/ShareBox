"""Real token usage, read from a provider's (non-streaming) response."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Usage:
    input_uncached: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0

    @property
    def input_total(self) -> int:
        return self.input_uncached + self.cache_read + self.cache_write


def _int(d: dict | None, key: str) -> int:
    v = (d or {}).get(key)
    return v if isinstance(v, int) and v > 0 else 0


def parse(kind: str, data: object) -> Usage | None:
    """None when the response carries no usage (the estimate is charged instead)."""
    if not isinstance(data, dict) or not isinstance(data.get("usage"), dict):
        return None
    u = data["usage"]
    if kind == "messages":
        # Anthropic: input_tokens excludes cached tokens, which are reported separately.
        return Usage(
            input_uncached=_int(u, "input_tokens"),
            cache_read=_int(u, "cache_read_input_tokens"),
            cache_write=_int(u, "cache_creation_input_tokens"),
            output=_int(u, "output_tokens"),
        )
    if kind == "responses":
        cached = _int(u.get("input_tokens_details"), "cached_tokens")
        total_in = _int(u, "input_tokens")
        return Usage(input_uncached=max(0, total_in - cached), cache_read=cached, output=_int(u, "output_tokens"))
    # Chat completions (OpenAI, and the Anthropic / Gemini OpenAI-compatible endpoints):
    # prompt_tokens includes cached tokens; completion_tokens includes reasoning tokens.
    cached = _int(u.get("prompt_tokens_details"), "cached_tokens")
    total_in = _int(u, "prompt_tokens")
    output = _int(u, "completion_tokens")
    # Some providers leave thinking tokens out of completion_tokens but count them in
    # total_tokens; they are billed as output, so charge any gap as output.
    gap = _int(u, "total_tokens") - total_in - output
    return Usage(input_uncached=max(0, total_in - cached), cache_read=cached, output=output + max(0, gap))
