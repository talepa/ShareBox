"""Keeps every request's cost knowable before it runs.

The reservation only protects the budget if the gateway can see everything that will be billed, at
the listed price. So: pricing options that cost more are dropped, tools that the provider runs and
bills itself are removed, and content the gateway can't measure is refused. The last also stops a
guest from reaching files or conversations stored in the owner's provider account.
"""

from sharebox.gateway.errors import GatewayError

# Faster or regional processing at a higher price than the list's.
_PRICED_OPTIONS = ("service_tier", "speed", "inference_geo")
# Run by the provider: billed per use, and they add input the gateway never sees.
_HOSTED_TOOLS = ("web_search", "web_fetch", "code_execution", "code_interpreter", "file_search",
                 "image_generation", "mcp", "advisor")
_HOSTED_FIELDS = ("web_search_options", "mcp_servers")
_STORED = {
    "previous_response_id": "earlier responses stored at the provider",
    "conversation": "conversations stored at the provider",
    "prompt": "prompts stored at the provider",
    "container": "provider containers",
}


def _refuse(what: str) -> GatewayError:
    return GatewayError(400, f"ShareBox can't use {what}, because it can't tell what they would cost. "
                        "Send the content in the request instead.", "content_not_measurable")


def _hosted(tool) -> bool:
    kind = tool.get("type") if isinstance(tool, dict) else None
    return isinstance(kind, str) and kind.startswith(_HOSTED_TOOLS)


def _check_content(node) -> None:
    if isinstance(node, list):
        for item in node:
            _check_content(item)
    elif isinstance(node, dict):
        kind = node.get("type")
        source = node.get("source")
        if kind == "document" and isinstance(source, dict) and source.get("type") in ("url", "file"):
            raise _refuse("documents by link or file id")
        if kind == "container_upload" or (kind == "image" and isinstance(source, dict) and source.get("type") == "file"):
            raise _refuse("files stored at the provider")
        if kind in ("file", "input_file", "input_image"):
            inner = node.get("file") if isinstance(node.get("file"), dict) else node
            if inner.get("file_id") or inner.get("file_url"):
                raise _refuse("files by link or file id")
        if kind == "item_reference":
            raise _refuse("items stored at the provider")
        for key in ("content", "output"):  # where blocks nest; tool inputs are free-form, so skip them
            _check_content(node.get(key))


def make_bounded(body: dict) -> list[str]:
    """Adjust `body` in place. Returns the hosted tools removed; raises if it can't be bounded."""
    for field, what in _STORED.items():
        if body.get(field):
            raise _refuse(what)
    for field in ("system", "messages", "input"):
        _check_content(body.get(field))
    for field in _PRICED_OPTIONS:
        body.pop(field, None)
    removed = [field for field in _HOSTED_FIELDS if body.pop(field, None)]
    tools = body.get("tools")
    if isinstance(tools, list):
        hosted = [t for t in tools if _hosted(t)]
        if hosted:
            removed += [t["type"] for t in hosted]
            body["tools"] = [t for t in tools if not _hosted(t)]
            if not body["tools"]:
                del body["tools"]
                body.pop("tool_choice", None)
    return removed
