"""Checks a provider API key before it is saved.

1. `check_format` rejects anything that isn't an official API key, in particular
   subscription / OAuth / session tokens (hard rule 1).
2. `validate_live` makes one cheap, read-only call (list models) to confirm the key works.

Neither function ever returns, logs or raises with the key itself or the
provider's response body (which could echo it).
"""

import enum

import httpx

from sharebox.config import get_settings


class LiveResult(enum.Enum):
    VALID = "valid"
    INVALID = "invalid"  # provider said 401/403
    UNREACHABLE = "unreachable"  # network error, timeout, or unexpected status


SUBSCRIPTION_MESSAGE = (
    "This looks like a subscription or sign-in token, not an API key. ShareBox only shares "
    "official provider API keys; sharing Claude Pro/Max, ChatGPT Plus or similar logins breaks "
    "provider terms."
)

_RULES: dict[str, dict] = {
    "anthropic": {
        "prefix": "sk-ant-api",
        "blocked": {
            "sk-ant-oat": SUBSCRIPTION_MESSAGE,  # Claude Pro/Max OAuth access token
            "sk-ant-ort": SUBSCRIPTION_MESSAGE,  # OAuth refresh token
            "sk-ant-admin": "Admin keys can't be shared. Use a regular API key.",
        },
        "hint": "Anthropic API keys start with sk-ant-api.",
    },
    "openai": {
        "prefix": "sk-",
        "blocked": {
            "eyJ": SUBSCRIPTION_MESSAGE,  # JWT, e.g. a ChatGPT session token
            "sk-admin-": "Admin keys can't be shared. Use a project API key.",
        },
        "hint": "OpenAI API keys start with sk-.",
    },
    "google": {
        "prefix": "AIza",
        "blocked": {
            "ya29.": SUBSCRIPTION_MESSAGE,  # Google OAuth access token
            "1//": SUBSCRIPTION_MESSAGE,  # Google OAuth refresh token
        },
        "hint": "Google AI Studio API keys start with AIza.",
    },
}


def check_format(provider: str, key: str) -> str | None:
    """Return an error message, or None if the key looks like a valid API key."""
    rules = _RULES.get(provider)
    if rules is None:
        return "Unsupported provider."
    for prefix, message in rules["blocked"].items():
        if key.startswith(prefix):
            return message
    if any(ch.isspace() for ch in key):
        return "The key contains spaces or line breaks. Paste just the key."
    if not 20 <= len(key) <= 512:
        return "That doesn't look like a complete API key."
    if not key.startswith(rules["prefix"]):
        return rules["hint"]
    return None


def _request_for(provider: str, key: str) -> tuple[str, dict[str, str]]:
    s = get_settings()
    if provider == "openai":
        return f"{s.openai_base_url}/v1/models", {"Authorization": f"Bearer {key}"}
    if provider == "anthropic":
        return f"{s.anthropic_base_url}/v1/models", {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        }
    if provider == "google":
        return f"{s.google_base_url}/v1beta/models", {"x-goog-api-key": key}
    raise ValueError("unsupported provider")


async def validate_live(provider: str, key: str) -> LiveResult:
    url, headers = _request_for(provider, key)
    try:
        async with httpx.AsyncClient(timeout=get_settings().provider_timeout_seconds) as client:
            resp = await client.get(url, headers=headers)
    except httpx.HTTPError:
        return LiveResult.UNREACHABLE
    if resp.status_code == 200:
        return LiveResult.VALID
    # Google answers 400 (API_KEY_INVALID) for a bad key.
    if resp.status_code in (401, 403) or (provider == "google" and resp.status_code == 400):
        return LiveResult.INVALID
    return LiveResult.UNREACHABLE
