"""Worst-case size of a request, before it runs.

Input tokens are over-estimated on purpose (UTF-8 bytes / 2.5, while real text averages about
4 characters per token), so the reservation is almost always above the real cost. Images get a
fixed allowance instead of being counted by their base64 size, and PDFs a cautious one. The output side is bounded by the
request's own output cap, which the gateway adds when the client didn't set one.
"""

import math

BYTES_PER_TOKEN = 2.5
IMAGE_TOKENS = 2500
# A PDF's text is compressed, so its size says little; allow a token per character, up to about the
# largest context window.
MAX_PDF_TOKENS = 1_000_000
_IMAGE_TYPES = {"image", "image_url", "input_image"}
_FREE_FORM = {"input_schema", "parameters", "metadata"}
_SKIP_KEYS = {"model", "stream", "stream_options"}

# Which field caps output for each upstream, in order of preference.
OUTPUT_FIELDS = {
    "messages": ["max_tokens"],
    "chat:openai": ["max_completion_tokens", "max_tokens"],
    "chat:anthropic": ["max_completion_tokens", "max_tokens"],
    "chat:google": ["max_completion_tokens", "max_tokens"],
    "responses": ["max_output_tokens"],
}
# The field the gateway adds when the client set none.
DEFAULT_FIELD = {
    "messages": "max_tokens",
    "chat:openai": "max_completion_tokens",
    "chat:anthropic": "max_tokens",
    "chat:google": "max_tokens",
    "responses": "max_output_tokens",
}


def _is_pdf(node: dict) -> bool:
    """A base64 PDF: Anthropic {"type": "base64", "media_type": "application/pdf"} or OpenAI file_data."""
    if node.get("type") == "base64" and node.get("media_type") == "application/pdf":
        return isinstance(node.get("data"), str)
    data = node.get("file_data")
    return isinstance(data, str) and data[:40].startswith("data:application/pdf")


def _walk(node, total: list[float], *, media: bool = True) -> None:
    """`media` is off inside free-form JSON (tool inputs and schemas), where something shaped like
    an image is just text to the model and must be counted in full."""
    if isinstance(node, dict):
        total[0] += 4  # structure overhead per object (role markers, separators)
        kind = node.get("type")  # may be anything, e.g. a JSON-schema property named "type"
        kind = kind if isinstance(kind, str) else ""
        if media and kind in _IMAGE_TYPES:
            total[0] += IMAGE_TOKENS
            return
        if media and _is_pdf(node):
            total[0] += min(MAX_PDF_TOKENS, len(node.get("data") or node["file_data"]))
            return
        for key, value in node.items():
            total[0] += len(key) / BYTES_PER_TOKEN
            free_form = key in _FREE_FORM or (key == "input" and kind.endswith("tool_use"))
            _walk(value, total, media=media and not free_form)
    elif isinstance(node, list):
        for item in node:
            _walk(item, total, media=media)
    elif isinstance(node, str):
        total[0] += len(node.encode("utf-8", "surrogatepass")) / BYTES_PER_TOKEN
    elif node is not None:
        total[0] += 1


def input_tokens(body: dict) -> int:
    total = [0.0]
    _walk({k: v for k, v in body.items() if k not in _SKIP_KEYS}, total)
    return math.ceil(total[0]) + 16


def long_cache(body) -> bool:
    """Does the request ask for the longer, dearer prompt cache (Anthropic ttl 1h, OpenAI 12h)?
    Any ttl other than the short ones counts, so a new option is over- rather than under-reserved."""
    if isinstance(body, dict):
        ttl = body.get("ttl")
        return (isinstance(ttl, str) and ttl not in ("5m", "30m")) or any(long_cache(v) for v in body.values())
    return isinstance(body, list) and any(long_cache(v) for v in body)


def output_cap(body: dict, kind: str) -> int | None:
    values = [body[f] for f in OUTPUT_FIELDS[kind] if isinstance(body.get(f), int) and body[f] > 0]
    return min(values) if values else None


def set_output_cap(body: dict, kind: str, value: int) -> None:
    present = [f for f in OUTPUT_FIELDS[kind] if f in body]
    for f in present or [DEFAULT_FIELD[kind]]:
        body[f] = value


def choices(body: dict, kind: str) -> int:
    """Chat completions can ask for n answers; each may use the full output cap."""
    n = body.get("n") if kind.startswith("chat:") else None
    return n if isinstance(n, int) and n > 1 else 1


def thinking_floor(body: dict) -> int:
    """Anthropic requires max_tokens > thinking.budget_tokens."""
    thinking = body.get("thinking")
    if isinstance(thinking, dict) and isinstance(thinking.get("budget_tokens"), int):
        return thinking["budget_tokens"] + 1
    return 0
