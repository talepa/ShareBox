"""A fake OpenAI + Anthropic + Gemini API, for tests and local runs. Costs nothing.

Run: python -m uvicorn sharebox.devtools.mock_provider:app --port 8009
then point OPENAI_BASE_URL, ANTHROPIC_BASE_URL and GOOGLE_BASE_URL at http://localhost:8009.

It accepts any key that looks like a real provider key, except one ending in "BAD" (answers 401).
Replies are a fixed "Mock reply" with usage: input = request JSON bytes / 4, output = min(cap, 40).
Tests steer it through MOCK and read what it received from CALLS.
"""

import asyncio
import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

# Test controls. reset() restores the defaults.
MOCK: dict = {}
CALLS: list[dict] = []


def reset() -> None:
    MOCK.clear()
    MOCK.update(
        status=200,          # answer with this HTTP status
        error_body=None,     # JSON body to send with a non-200 status
        output_tokens=40,    # tokens "generated" (capped by the request's output cap)
        fill_output=False,   # True: use the whole output cap (worst case)
        cache_read=0,        # cached input tokens to report
        cache_write=0,
        no_usage=False,      # leave usage out of the response
        delay=0.0,           # seconds to wait before answering
    )
    CALLS.clear()


reset()
app = FastAPI(title="Mock provider")


def _key(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:]
    return request.headers.get("x-api-key") or request.headers.get("x-goog-api-key") or ""


async def _common(request: Request, cap_fields: list[str]):
    raw = await request.body()
    body = json.loads(raw) if raw else {}
    CALLS.append({"path": request.url.path, "headers": dict(request.headers), "body": body})
    if MOCK["delay"]:
        await asyncio.sleep(MOCK["delay"])
    key = _key(request)
    if not key or key.endswith("BAD"):
        return None, None, JSONResponse(
            {"error": {"type": "authentication_error", "message": f"Incorrect API key provided: {key[:8]}****{key[-4:]}"}},
            status_code=401,
        )
    if MOCK["status"] != 200:
        return None, None, JSONResponse(MOCK["error_body"] or {"error": {"message": "mock failure"}}, status_code=MOCK["status"])
    caps = [body[f] for f in cap_fields if isinstance(body.get(f), int)]
    cap = min(caps) if caps else 4096
    out = cap if MOCK["fill_output"] else min(cap, MOCK["output_tokens"])
    return body, (len(raw) // 4, out), None


@app.post("/v1/messages")
async def messages(request: Request):
    body, sizes, err = await _common(request, ["max_tokens"])
    if err:
        return err
    data = {
        "id": "msg_mock", "type": "message", "role": "assistant", "model": body.get("model"),
        "content": [{"type": "text", "text": "Mock reply"}], "stop_reason": "end_turn",
        "usage": {"input_tokens": sizes[0], "output_tokens": sizes[1],
                  "cache_read_input_tokens": MOCK["cache_read"], "cache_creation_input_tokens": MOCK["cache_write"]},
    }
    if MOCK["no_usage"]:
        data.pop("usage")
    return data


@app.post("/v1/messages/count_tokens")
async def count_tokens(request: Request):
    body, sizes, err = await _common(request, [])
    return err or {"input_tokens": sizes[0]}


async def _chat(request: Request):
    body, sizes, err = await _common(request, ["max_completion_tokens", "max_tokens"])
    if err:
        return err
    n = body.get("n") or 1
    data = {
        "id": "chatcmpl-mock", "object": "chat.completion", "created": 0, "model": body.get("model"),
        "choices": [{"index": i, "message": {"role": "assistant", "content": "Mock reply"}, "finish_reason": "stop"} for i in range(n)],
        "usage": {"prompt_tokens": sizes[0] + MOCK["cache_read"], "completion_tokens": sizes[1] * n,
                  "total_tokens": sizes[0] + MOCK["cache_read"] + sizes[1] * n,
                  "prompt_tokens_details": {"cached_tokens": MOCK["cache_read"]}},
    }
    if MOCK["no_usage"]:
        data.pop("usage")
    return data


app.post("/v1/chat/completions")(_chat)
app.post("/v1beta/openai/chat/completions")(_chat)


@app.post("/v1/responses")
async def responses(request: Request):
    body, sizes, err = await _common(request, ["max_output_tokens"])
    if err:
        return err
    data = {
        "id": "resp_mock", "object": "response", "status": "completed", "model": body.get("model"),
        "output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Mock reply"}]}],
        "usage": {"input_tokens": sizes[0], "output_tokens": sizes[1], "total_tokens": sum(sizes),
                  "input_tokens_details": {"cached_tokens": 0}},
    }
    if MOCK["no_usage"]:
        data.pop("usage")
    return data


@app.get("/v1/models")
@app.get("/v1beta/models")
async def models(request: Request):
    key = _key(request)
    if not key or key.endswith("BAD"):
        return JSONResponse({"error": {"message": "invalid key"}}, status_code=401)
    return {"data": []}
