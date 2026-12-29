import httpx
import pytest
import respx

from sharebox.providers.validate import (
    SUBSCRIPTION_MESSAGE,
    LiveResult,
    check_format,
    validate_live,
)

ANTHROPIC_OK = "sk-ant-api03-" + "a" * 40
OPENAI_OK = "sk-proj-" + "b" * 40
GOOGLE_OK = "AIza" + "c" * 35


@pytest.mark.parametrize(
    "provider,key",
    [("anthropic", ANTHROPIC_OK), ("openai", OPENAI_OK), ("openai", "sk-" + "d" * 40), ("google", GOOGLE_OK)],
)
def test_accepts_real_api_key_shapes(provider, key):
    assert check_format(provider, key) is None


@pytest.mark.parametrize(
    "provider,key",
    [
        ("anthropic", "sk-ant-oat01-" + "x" * 40),  # Claude Pro/Max OAuth token
        ("anthropic", "sk-ant-ort01-" + "x" * 40),
        ("openai", "eyJhbGciOiJSUzI1NiJ9." + "x" * 40),  # JWT / ChatGPT session
        ("google", "ya29." + "x" * 40),  # Google OAuth access token
    ],
)
def test_rejects_subscription_and_oauth_tokens(provider, key):
    assert check_format(provider, key) == SUBSCRIPTION_MESSAGE


@pytest.mark.parametrize(
    "provider,key,fragment",
    [
        ("anthropic", "sk-ant-admin01-" + "x" * 40, "Admin keys"),
        ("openai", "sk-admin-" + "x" * 40, "Admin keys"),
        ("openai", "sk-abc def" + "x" * 30, "spaces"),
        ("openai", "sk-short", "complete"),
        ("anthropic", OPENAI_OK, "sk-ant-api"),
        ("google", OPENAI_OK, "AIza"),
        ("mistral", OPENAI_OK, "Unsupported"),
    ],
)
def test_rejects_wrong_shapes(provider, key, fragment):
    msg = check_format(provider, key)
    assert msg and fragment in msg
    assert key not in msg


@respx.mock
@pytest.mark.parametrize(
    "provider,url,key,header,expected",
    [
        ("openai", "https://api.openai.com/v1/models", OPENAI_OK, "authorization", f"Bearer {OPENAI_OK}"),
        ("anthropic", "https://api.anthropic.com/v1/models", ANTHROPIC_OK, "x-api-key", ANTHROPIC_OK),
        ("google", "https://generativelanguage.googleapis.com/v1beta/models", GOOGLE_OK, "x-goog-api-key", GOOGLE_OK),
    ],
)
async def test_live_valid_sends_key_in_header_not_url(provider, url, key, header, expected):
    route = respx.get(url).mock(return_value=httpx.Response(200, json={"data": []}))
    assert await validate_live(provider, key) is LiveResult.VALID
    sent = route.calls.last.request
    assert sent.headers[header] == expected
    assert key not in str(sent.url)


@respx.mock
@pytest.mark.parametrize("status,expected", [(401, LiveResult.INVALID), (403, LiveResult.INVALID),
                                             (500, LiveResult.UNREACHABLE), (429, LiveResult.UNREACHABLE)])
async def test_live_status_mapping(status, expected):
    respx.get("https://api.openai.com/v1/models").mock(return_value=httpx.Response(status))
    assert await validate_live("openai", OPENAI_OK) is expected


@respx.mock
async def test_google_400_means_invalid_key():
    respx.get("https://generativelanguage.googleapis.com/v1beta/models").mock(
        return_value=httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT"}})
    )
    assert await validate_live("google", GOOGLE_OK) is LiveResult.INVALID


@respx.mock
async def test_network_error_is_unreachable():
    respx.get("https://api.anthropic.com/v1/models").mock(side_effect=httpx.ConnectError("boom"))
    assert await validate_live("anthropic", ANTHROPIC_OK) is LiveResult.UNREACHABLE
