"""Server-sent-event pass-through that watches for usage as the events go by.

Events are forwarded byte for byte, except one: when the gateway itself asked an OpenAI-format
provider for a final usage chunk (stream_options.include_usage) and the client didn't, that extra
chunk is dropped so the client sees exactly what it asked for.

Nothing from the content is kept: text deltas are only measured (byte counts), to estimate the
output of a stream that ends before the provider reports usage.
"""

import json
import math
from collections.abc import AsyncIterator

from sharebox.gateway.estimate import BYTES_PER_TOKEN
from sharebox.gateway.usage import Usage, parse

_SEPARATORS = (b"\r\n\r\n", b"\n\n")
_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def _bytes(value) -> int:
    return len(value.encode("utf-8")) if isinstance(value, str) else 0


class StreamTracker:
    def __init__(self, kind: str, drop_usage_chunk: bool = False):
        self.kind = kind
        self.drop_usage_chunk = drop_usage_chunk
        self.complete = False  # the provider reported final usage
        self.started = False  # Anthropic: message_start seen (input usage known)
        self.text_bytes = 0
        self._anthropic: dict[str, int] = {}
        self._final: dict | None = None
        self._buffer = b""

    async def feed(self, chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        """Yield complete events (raw bytes) to forward to the client."""
        async for chunk in chunks:
            self._buffer += chunk
            while True:
                cut = min(
                    ((i, len(sep)) for sep in _SEPARATORS if (i := self._buffer.find(sep)) >= 0),
                    default=None,
                )
                if cut is None:
                    break
                end = cut[0] + cut[1]
                event, self._buffer = self._buffer[:end], self._buffer[end:]
                if self._observe(event):
                    yield event
        if self._buffer:
            event, self._buffer = self._buffer, b""
            if self._observe(event):
                yield event

    def _observe(self, event: bytes) -> bool:
        """Read one event. Returns False if it must not be forwarded."""
        lines = event.decode("utf-8", errors="replace").splitlines()
        data = "\n".join(line[5:].lstrip() for line in lines if line.startswith("data:"))
        if not data or data == "[DONE]":
            return True
        try:
            obj = json.loads(data)
        except ValueError:
            return True
        if not isinstance(obj, dict):
            return True
        if self.kind == "messages":
            self._anthropic_event(obj)
            return True
        if self.kind == "responses":
            self._responses_event(obj)
            return True
        return self._chat_event(obj)

    def _merge(self, usage) -> None:
        if isinstance(usage, dict):
            for k in _USAGE_KEYS:
                v = usage.get(k)
                if isinstance(v, int):
                    self._anthropic[k] = max(self._anthropic.get(k, 0), v)

    def _anthropic_event(self, obj: dict) -> None:
        t = obj.get("type")
        if t == "message_start":
            self.started = True
            self._merge((obj.get("message") or {}).get("usage"))
        elif t == "message_delta":
            self._merge(obj.get("usage"))
        elif t == "message_stop":
            self.complete = True
        elif t == "content_block_delta":
            d = obj.get("delta") or {}
            self.text_bytes += _bytes(d.get("text")) + _bytes(d.get("thinking")) + _bytes(d.get("partial_json"))

    def _chat_event(self, obj: dict) -> bool:
        for choice in obj.get("choices") or []:
            d = (choice or {}).get("delta") or {}
            self.text_bytes += _bytes(d.get("content")) + _bytes(d.get("reasoning_content")) + _bytes(d.get("refusal"))
            for call in d.get("tool_calls") or []:
                self.text_bytes += _bytes(((call or {}).get("function") or {}).get("arguments"))
        if isinstance(obj.get("usage"), dict):
            self._final = obj
            self.complete = True
            if self.drop_usage_chunk and not obj.get("choices"):
                return False
        return True

    def _responses_event(self, obj: dict) -> None:
        t = str(obj.get("type", ""))
        if t.endswith(".delta"):
            self.text_bytes += _bytes(obj.get("delta"))
        if t in ("response.completed", "response.incomplete", "response.failed"):
            response = obj.get("response") or {}
            if isinstance(response.get("usage"), dict):
                self._final = response
                self.complete = True

    def usage(self) -> tuple[Usage | None, bool]:
        """(usage, exact). Exact when the provider reported it; otherwise a best estimate:
        Anthropic's input is known from message_start and the output is measured from the text.
        None when nothing reliable is known (the caller charges the reservation)."""
        if self.complete:
            if self.kind == "messages":
                return parse("messages", {"usage": self._anthropic}), True
            return parse(self.kind, self._final), True
        if self.kind == "messages" and self.started:
            measured = math.ceil(self.text_bytes / BYTES_PER_TOKEN)
            return Usage(
                input_uncached=self._anthropic.get("input_tokens", 0),
                cache_read=self._anthropic.get("cache_read_input_tokens", 0),
                cache_write=self._anthropic.get("cache_creation_input_tokens", 0),
                output=max(self._anthropic.get("output_tokens", 0), measured),
            ), False
        return None, False
