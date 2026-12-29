"""Errors in the shape each client expects, with nothing secret in them."""

import json
import re

from fastapi.responses import JSONResponse

ANTHROPIC = "anthropic"
OPENAI = "openai"

_ANTHROPIC_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    413: "request_too_large",
    429: "rate_limit_error",
    502: "api_error",
    504: "api_error",
}
_OPENAI_TYPES = {
    400: "invalid_request_error",
    401: "invalid_request_error",
    403: "permission_denied",
    404: "not_found",
    413: "invalid_request_error",
    429: "rate_limit_exceeded",
}


class GatewayError(Exception):
    def __init__(self, status: int, message: str, code: str, headers: dict[str, str] | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.headers = headers or {}


def error_response(fmt: str, err: GatewayError) -> JSONResponse:
    if fmt == ANTHROPIC:
        body = {
            "type": "error",
            "error": {"type": _ANTHROPIC_TYPES.get(err.status, "api_error"), "message": err.message},
        }
    else:
        body = {
            "error": {
                "message": err.message,
                "type": _OPENAI_TYPES.get(err.status, "api_error"),
                "code": err.code,
            }
        }
    headers = {"Cache-Control": "no-store", **err.headers}
    return JSONResponse(body, status_code=err.status, headers=headers)


# Anything that looks like a credential: provider keys, ShareBox keys, bearer tokens.
_SECRETISH = re.compile(
    r"(sk-[A-Za-z0-9_\-*.]{3,}|AIza[0-9A-Za-z_\-*]{3,}|ya29\.[0-9A-Za-z_\-.]+|Bearer\s+\S+)"
)


def scrub(text: str, *secrets: str) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "[redacted]")
    return _SECRETISH.sub("[redacted]", text)


def sanitize_provider_error(body: bytes, *secrets: str) -> str:
    """Pull a human message out of a provider error body and strip anything key-like."""
    message = ""
    try:
        data = json.loads(body)
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            message = str(err.get("message") or err.get("type") or "")
        elif isinstance(err, str):
            message = err
        elif isinstance(data, dict) and "message" in data:
            message = str(data["message"])
        elif isinstance(data, list) and data and isinstance(data[0], dict):
            inner = data[0].get("error", {})
            message = str(inner.get("message", "")) if isinstance(inner, dict) else ""
    except (ValueError, UnicodeDecodeError):
        message = ""
    message = scrub(message[:500], *secrets).strip()
    return message or "The provider returned an error."
