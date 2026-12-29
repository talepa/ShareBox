"""Worst-case size of a request, before it runs.

Input tokens are over-estimated on purpose (UTF-8 bytes / 2.5, while real text averages about
4 characters per token), so the reservation is almost always above the real cost. Images get a
fixed allowance instead of being counted by their base64 size. The output side is bounded by the
request's own output cap, which the gateway adds when the client didn't set one.
"""

import math
import re

BYTES_PER_TOKEN = 2.5
IMAGE_TOKENS = 2500
DOC_BYTES_PER_TOKEN = 30  # base64 PDFs and other documents
_IMAGE_TYPES = {"image", "image_url", "input_image"}
_BASE64ISH = re.compile(r"^(data:[\w/+.-]+;base64,)?[A-Za-z0-9+/=]+$")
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


def _walk(node, total: list[float]) -> None:
    if isinstance(node, dict):
        total[0] += 4  # structure overhead per object (role markers, separators)
        kind = node.get("type")  # may be anything, e.g. a JSON-schema property named "type"
        if isinstance(kind, str) and kind in _IMAGE_TYPES:
            total[0] += IMAGE_TOKENS
            return
        for key, value in node.items():
            if key in _SKIP_KEYS:
                continue
            total[0] += len(key) / BYTES_PER_TOKEN
            _walk(value, total)
    elif isinstance(node, list):
        for item in node:
            _walk(item, total)
    elif isinstance(node, str):
        if len(node) >= 1000 and _BASE64ISH.match(node[:300] + node[-300:]):
            total[0] += len(node) / DOC_BYTES_PER_TOKEN
        else:
            total[0] += len(node.encode("utf-8")) / BYTES_PER_TOKEN
    elif node is not None:
        total[0] += 1


def input_tokens(body: dict) -> int:
    total = [0.0]
    _walk(body, total)
    return math.ceil(total[0]) + 16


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
