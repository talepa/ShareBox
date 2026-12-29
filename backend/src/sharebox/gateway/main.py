"""The ShareBox gateway: OpenAI- and Anthropic-compatible endpoints over the owner's keys.

Run: python -m uvicorn sharebox.gateway.main:app --port 8001

Every request: authenticate the guest key -> check the grant (read fresh, no cache) -> check the
model and provider -> rate limit -> reserve the worst-case cost -> forward with the owner's key
-> charge the real cost and release the rest -> write a usage record (numbers only).
Streams (SSE) are relayed event by event and settled when they end, are cancelled, or break.

Nothing here logs or stores request/response bodies, owner keys or guest keys.
"""

import asyncio
import contextlib
import json
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy import select

from sharebox.config import check_production, get_settings
from sharebox.core import vault
from sharebox.core.guest_keys import GUEST_KEY_PREFIX
from sharebox.core.security import hash_token
from sharebox.db import get_engine, new_session
from sharebox.gateway import bounds, budget, estimate
from sharebox.gateway import usage as usage_mod
from sharebox.gateway.stream import StreamTracker
from sharebox.gateway.errors import (
    ANTHROPIC,
    OPENAI,
    GatewayError,
    error_response,
    sanitize_provider_error,
)
from sharebox.grants import effective_status, reload
from sharebox.models import Grant, GuestKey, ProviderKey
from sharebox.pricing import MICRO, Price, cost_micro, find_price, model_matches, priced_models, worst_case_micro

log = logging.getLogger("sharebox.gateway")

PROVIDER_NAMES = {"openai": "OpenAI", "anthropic": "Anthropic", "google": "Google"}
CLEANUP_EVERY_SECONDS = 30

_ENDED = {
    "paused": "Access is paused by the owner.",
    "revoked": "Access ended: the owner revoked it.",
    "expired": "Access ended: the time is up.",
    "exhausted": "Access ended: the budget is used up.",
    "pending": "This grant hasn't started yet.",
}


@dataclass(frozen=True)
class Endpoint:
    name: str
    fmt: str
    providers: tuple[str, ...]


MESSAGES = Endpoint("messages", ANTHROPIC, ("anthropic",))
COUNT_TOKENS = Endpoint("count_tokens", ANTHROPIC, ("anthropic",))
CHAT = Endpoint("chat", OPENAI, ("openai", "anthropic", "google"))
RESPONSES = Endpoint("responses", OPENAI, ("openai",))


def _kind(ep: Endpoint, provider: str) -> str:
    return f"chat:{provider}" if ep is CHAT else ep.name


def _upstream(kind: str, secret: str, request: Request) -> tuple[str, dict[str, str]]:
    s = get_settings()
    json_ct = {"content-type": "application/json"}
    if kind in ("messages", "count_tokens"):
        headers = {
            **json_ct,
            "x-api-key": secret,
            "anthropic-version": request.headers.get("anthropic-version", "2023-06-01"),
        }
        if beta := request.headers.get("anthropic-beta"):
            headers["anthropic-beta"] = beta
        path = "/v1/messages" if kind == "messages" else "/v1/messages/count_tokens"
        # Anthropic's SDK (and Claude Code) send ?beta=true for beta features; keep only that.
        query = "?beta=true" if request.query_params.get("beta") == "true" else ""
        return f"{s.anthropic_base_url}{path}{query}", headers
    bearer = {**json_ct, "authorization": f"Bearer {secret}"}
    if kind == "chat:openai":
        return f"{s.openai_base_url}/v1/chat/completions", bearer
    if kind == "responses":
        return f"{s.openai_base_url}/v1/responses", bearer
    if kind == "chat:anthropic":
        return f"{s.anthropic_base_url}/v1/chat/completions", {**bearer, "x-api-key": secret}
    if kind == "chat:google":
        return f"{s.google_base_url}/v1beta/openai/chat/completions", bearer
    raise ValueError(kind)


def _guest_key(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return request.headers.get("x-api-key")


async def _load_grant(db, key: str | None) -> tuple[Grant, GuestKey]:
    if not key or not key.startswith(GUEST_KEY_PREFIX):
        raise GatewayError(401, "Invalid ShareBox key. Use the sk-share-… key from your ShareBox access page.", "invalid_api_key")
    gk = (
        await db.execute(select(GuestKey).where(GuestKey.key_hash == hash_token(key), GuestKey.revoked_at.is_(None)))
    ).scalar_one_or_none()
    if gk is None:
        raise GatewayError(401, "Invalid ShareBox key. It may have been replaced or revoked.", "invalid_api_key")
    if gk.expires_at is not None and gk.expires_at <= datetime.now(UTC):
        raise GatewayError(401, "This ShareBox key has expired. Reload the chat to get a new one.", "expired_api_key")
    return await reload(db, gk.grant_id), gk


def _check_active(g: Grant) -> None:
    st = effective_status(g)
    if st != "active":
        raise GatewayError(403, _ENDED.get(st, "Access is not active."), f"grant_{st}")


def _check_model_allowed(g: Grant, model: str) -> None:
    allowed = list(g.allowed_models or [])
    if allowed and not any(model_matches(p, model) for p in allowed):
        raise GatewayError(
            403, f"Model '{model}' isn't allowed on this grant. Allowed: {', '.join(allowed)}.", "model_not_allowed"
        )


def _owner_key(g: Grant, provider: str) -> ProviderKey:
    link = next((link for link in g.key_links if link.provider == provider), None)
    name = PROVIDER_NAMES[provider]
    if link is None:
        raise GatewayError(403, f"This grant doesn't include {name} models.", "provider_not_allowed")
    pk = link.provider_key
    if pk.status != "active" or not pk.encrypted_key:
        raise GatewayError(403, f"The owner removed the {name} key for this grant.", "provider_key_removed")
    return pk


async def _resolve(db, g: Grant, ep: Endpoint, model: str) -> tuple[Price, ProviderKey]:
    _check_model_allowed(g, model)
    price = await find_price(db, model, list(ep.providers))
    if price is None:
        raise GatewayError(
            400,
            f"ShareBox has no price for model '{model}', so it can't keep it within budget. "
            "Pick another model or ask the owner to add a price.",
            "model_not_priced",
        )
    return price, _owner_key(g, price.provider)


def _usd(micro: int) -> str:
    return f"${micro / MICRO:,.2f}" if micro >= 10_000 else f"${micro / MICRO:,.4f}"


async def _precheck(request: Request) -> None:
    """Refuse strangers and ended grants before reading a body that can be tens of megabytes.
    The grant is read again, fresh, once the body is in."""
    async with new_session() as db:
        g, _ = await _load_grant(db, _guest_key(request))
        _check_active(g)


async def _parse_body(request: Request) -> dict:
    limit = get_settings().gateway_max_body_bytes
    too_large = GatewayError(413, "Request is too large.", "request_too_large")
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > limit:
        raise too_large
    raw = bytearray()
    async for chunk in request.stream():  # chunked bodies don't declare a size, so count as we go
        raw += chunk
        if len(raw) > limit:
            raise too_large
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise GatewayError(400, "The request body must be JSON.", "invalid_json") from None
    if not isinstance(body, dict):
        raise GatewayError(400, "The request body must be a JSON object.", "invalid_json")
    return body


def _model_of(body: dict) -> str:
    model = body.get("model")
    if not isinstance(model, str) or not model.strip():
        raise GatewayError(400, "The request must name a model.", "model_required")
    return model.strip()


def create_app(upstream_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = get_settings()
    http = httpx.AsyncClient(
        transport=upstream_transport,
        timeout=httpx.Timeout(settings.gateway_upstream_timeout_seconds, connect=10.0),
        follow_redirects=False,
    )

    async def cleanup_loop() -> None:
        while True:
            await asyncio.sleep(CLEANUP_EVERY_SECONDS)
            try:
                async with new_session() as db:
                    n = await budget.cleanup(db)
                if n:
                    log.warning("released %d stale reservation(s)", n)
            except Exception:  # keep the loop alive; the next pass retries
                log.exception("stale-reservation cleanup failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        check_production(get_settings())
        vault.check_configured()
        get_engine()
        task = asyncio.create_task(cleanup_loop())
        yield
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        if tasks:  # let streams that are still settling finish (anything left is caught by cleanup)
            await asyncio.wait(tasks, timeout=10)
        await http.aclose()

    app = FastAPI(title="ShareBox gateway", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.http = http
    # Stream readers that may outlive their response (to settle after a client hangs up).
    tasks: set[asyncio.Task] = set()
    app.state.tasks = tasks

    def provider_error(resp_status: int, content: bytes, resp_headers, secret: str, provider: str) -> GatewayError:
        """A provider refusal, in our words. Providers don't bill failed requests."""
        name = PROVIDER_NAMES[provider]
        if resp_status in (401, 403):
            return GatewayError(502, f"{name} rejected the owner's API key. Ask the owner to check it.", "provider_auth_failed")
        extra = {"retry-after": resp_headers["retry-after"]} if "retry-after" in resp_headers else {}
        status = resp_status if 400 <= resp_status < 600 else 502
        return GatewayError(status, f"{name}: {sanitize_provider_error(content, secret)}", "provider_error", extra)

    async def finish(rid, *, grant_id, price: Price, model: str, endpoint: str, worst: int, started: float,
                     long_cache: bool,
                     used: usage_mod.Usage | None, exact: bool, cost: int | None, status_label: str,
                     http_status: int | None) -> None:
        """Charge and record one request. `cost=None` means: work it out from `used`."""
        if cost is None:
            if used is None:
                cost = worst  # no usage known: charge the reservation
            else:
                # Where the provider doesn't say how cache writes were billed, assume the dearer way.
                fresh, written, kept_long = used.input_uncached, used.cache_write, used.cache_write_long
                if not used.writes_reported:
                    fresh, written = 0, written + fresh
                if kept_long is None:
                    kept_long = written if long_cache else 0
                cost = cost_micro(price, input_uncached=fresh, cache_read=used.cache_read, cache_write=written,
                                  output=used.output, cache_write_long=kept_long)
                if not exact:
                    cost = min(cost, worst)  # an estimate never exceeds the reservation
                elif cost > worst:
                    log.warning("request cost above its reservation grant=%s model=%s", grant_id, model)
        record = {
            "grant_id": grant_id, "provider": price.provider, "model": model, "endpoint": endpoint,
            "input_tokens": used.input_total if used else 0, "output_tokens": used.output if used else 0,
            "cache_read_tokens": used.cache_read if used else 0, "cache_write_tokens": used.cache_write if used else 0,
            "estimate_micro": worst, "status": status_label, "http_status": http_status,
            "latency_ms": int((time.monotonic() - started) * 1000),
        }
        async with new_session() as db:
            await budget.settle(db, rid, cost, record)
        log.info("request grant=%s model=%s status=%s http=%s cost_micro=%d latency_ms=%d",
                 grant_id, model, status_label, http_status, cost, record["latency_ms"])

    def track(task: asyncio.Task) -> None:
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def run_metered(request: Request, ep: Endpoint) -> Response:
        await _precheck(request)
        body = await _parse_body(request)
        key = _guest_key(request)
        async with new_session() as db:
            g, _ = await _load_grant(db, key)
            _check_active(g)
            streaming = body.get("stream") is True
            model = _model_of(body)
            price, pkey = await _resolve(db, g, ep, model)
            kind = _kind(ep, price.provider)

            if (wait := await budget.hit_rate_limit(db, g.id, g.rate_limit_per_min)) is not None:
                raise GatewayError(
                    429, f"Rate limit of {g.rate_limit_per_min} requests per minute reached. Retry in {wait} s.",
                    "rate_limit_exceeded", {"retry-after": str(wait)},
                )

            # Worst case: estimated input + the full output cap (n answers each).
            removed_tools = bounds.make_bounded(body)
            in_tok = estimate.input_tokens(body)
            cap = estimate.output_cap(body, kind)
            n = estimate.choices(body, kind)
            long_cache = estimate.long_cache(body)
            requested = cap or settings.gateway_default_max_output
            out = requested
            remaining = g.budget_micro - g.spent_micro - g.reserved_micro
            worst = worst_case_micro(price, input_tokens=in_tok, max_output=requested * n, long_cache=long_cache)
            if worst > remaining:
                # Lower the output cap to what the remaining budget can pay for, if that's enough to be useful.
                in_cost = worst_case_micro(price, input_tokens=in_tok, max_output=0, long_cache=long_cache)
                out_rate = price.for_input(in_tok).output_per_m
                fit = (remaining - in_cost) * MICRO // (out_rate * n) if out_rate else requested
                floor = max(settings.gateway_min_output, estimate.thinking_floor(body))
                if fit < floor:
                    raise GatewayError(
                        403,
                        f"Not enough budget left for this request: it could cost up to {_usd(worst)}, "
                        f"and {_usd(max(0, remaining))} is left. Try a shorter context or ask the owner to top up.",
                        "budget_insufficient",
                    )
                out = min(requested, fit)
                worst = worst_case_micro(price, input_tokens=in_tok, max_output=out * n, long_cache=long_cache)
            estimate.set_output_cap(body, kind, out)  # always: two different caps in one request become one

            # OpenAI-format streams report usage only when asked; ask, and hide the extra chunk
            # from a client that didn't ask for it.
            drop_usage_chunk = False
            if streaming and kind.startswith("chat:"):
                opts = body.get("stream_options") if isinstance(body.get("stream_options"), dict) else {}
                if not opts.get("include_usage"):
                    body["stream_options"] = {**opts, "include_usage": True}
                    drop_usage_chunk = True

            # Decrypt before reserving, so a vault problem never leaves money held.
            try:
                secret = vault.decrypt(pkey.encrypted_key, pkey.id)
            except vault.VaultError:
                raise GatewayError(502, "The owner's provider key can't be used right now.", "provider_key_unavailable") from None

            grant_id = g.id  # plain value: a failed reserve rolls back and expires `g`
            rid = await budget.reserve(
                db, grant_id, worst, provider=price.provider, model=model, endpoint=ep.name,
                ttl_seconds=settings.gateway_upstream_timeout_seconds + 120,
            )
            if rid is None:
                _check_active(await reload(db, grant_id))
                raise GatewayError(
                    403, "Not enough budget left for this request right now (other requests are using it). "
                    "Try again in a moment, or with a shorter context.", "budget_insufficient",
                )

        url, headers = _upstream(kind, secret, request)
        started = time.monotonic()
        meta = {"grant_id": grant_id, "price": price, "model": model, "endpoint": ep.name, "worst": worst, "started": started,
                "long_cache": long_cache}
        out_headers = {"cache-control": "no-store"}
        if cap != out:
            out_headers["x-sharebox-output-cap"] = str(out)
        if removed_tools:
            out_headers["x-sharebox-removed-tools"] = str(len(removed_tools))
        name = PROVIDER_NAMES[price.provider]

        # Until the response is handed over, any failure settles here.
        outcome: dict = {"used": None, "exact": False, "cost": worst, "status_label": "upstream_failed", "http_status": None}
        handed_off = False
        try:
            try:
                req = http.build_request("POST", url, content=json.dumps(body).encode(), headers=headers)
                resp = await http.send(req, stream=streaming)
            except httpx.ConnectError:
                outcome["cost"] = 0  # never reached the provider, so nothing was billed
                raise GatewayError(502, f"Couldn't reach {name}. Try again.", "upstream_unreachable") from None
            except httpx.TimeoutException:
                raise GatewayError(504, f"{name} took too long to answer.", "upstream_timeout") from None
            except httpx.HTTPError:
                raise GatewayError(502, f"The connection to {name} failed.", "upstream_failed") from None
            outcome["http_status"] = resp.status_code

            if not resp.is_success:
                content = await resp.aread() if streaming else resp.content
                await resp.aclose()
                outcome.update(cost=0, status_label="provider_error")
                raise provider_error(resp.status_code, content, resp.headers, secret, price.provider)

            if not streaming:
                try:
                    data = resp.json()
                except ValueError:
                    data = None
                used = usage_mod.parse(kind, data)
                outcome.update(used=used, exact=used is not None, cost=None, status_label="ok")
                return Response(resp.content, status_code=resp.status_code, media_type="application/json", headers=out_headers)

            handed_off = True
            return stream_response(resp, kind, drop_usage_chunk, rid, meta, out_headers)
        finally:
            if not handed_off:
                await asyncio.shield(finish(rid, **meta, **outcome))

    def stream_response(resp: httpx.Response, kind: str, drop_usage_chunk: bool, rid, meta: dict,
                        out_headers: dict) -> StreamingResponse:
        """Relay the provider's events as they arrive and settle when the stream is over.

        A separate task reads the provider, so if the client hangs up the reading can carry on:
        OpenAI-format streams are read to the end to get the provider's real usage; Anthropic
        streams stop at once (usage so far is known from the events already seen).
        """
        tracker = StreamTracker(kind, drop_usage_chunk)
        queue: asyncio.Queue = asyncio.Queue()
        client_gone = asyncio.Event()

        async def pump() -> None:
            status_label = "ok"
            try:
                async with contextlib.aclosing(tracker.feed(resp.aiter_bytes())) as events:
                    async for event in events:
                        if client_gone.is_set():
                            if kind == "messages":
                                break
                            continue  # keep reading for the usage at the end
                        await queue.put(event)
                if client_gone.is_set():
                    status_label = "cancelled"
                elif not tracker.complete:
                    status_label = "incomplete"
            except httpx.HTTPError:
                status_label = "cancelled" if client_gone.is_set() else "stream_error"
            except asyncio.CancelledError:  # gateway shutting down
                status_label = "stream_error"
                raise
            finally:
                await queue.put(None)
                await resp.aclose()
                used, exact = tracker.usage()
                await finish(rid, **meta, used=used, exact=exact, cost=None, status_label=status_label,
                             http_status=resp.status_code)

        reader = asyncio.create_task(pump())
        track(reader)

        async def relay():
            try:
                while (event := await queue.get()) is not None:
                    yield event
                await asyncio.shield(reader)  # end the response only once it's settled
            finally:
                if not reader.done():
                    client_gone.set()

        media = resp.headers.get("content-type", "text/event-stream")
        return StreamingResponse(relay(), status_code=resp.status_code, media_type=media,
                                 # no-transform: proxies that compress (Next.js, many CDNs) would otherwise
                                 # buffer the whole stream before passing it on.
                                 headers={**out_headers, "cache-control": "no-cache, no-transform",
                                          "x-accel-buffering": "no"})

    async def count_tokens(request: Request) -> Response:
        await _precheck(request)
        body = await _parse_body(request)
        async with new_session() as db:
            g, _ = await _load_grant(db, _guest_key(request))
            _check_active(g)
            model = _model_of(body)
            _check_model_allowed(g, model)
            pkey = _owner_key(g, "anthropic")
            if (wait := await budget.hit_rate_limit(db, g.id, g.rate_limit_per_min)) is not None:
                raise GatewayError(429, f"Rate limit reached. Retry in {wait} s.", "rate_limit_exceeded", {"retry-after": str(wait)})
            try:
                secret = vault.decrypt(pkey.encrypted_key, pkey.id)
            except vault.VaultError:
                raise GatewayError(502, "The owner's provider key can't be used right now.", "provider_key_unavailable") from None
        url, headers = _upstream("count_tokens", secret, request)
        try:
            resp = await http.post(url, content=json.dumps(body).encode(), headers=headers)
        except httpx.HTTPError:
            raise GatewayError(502, "Couldn't reach Anthropic. Try again.", "upstream_failed") from None
        if resp.is_success:
            return Response(resp.content, status_code=resp.status_code, media_type="application/json")
        if resp.status_code in (401, 403):
            raise GatewayError(502, "Anthropic rejected the owner's API key. Ask the owner to check it.", "provider_auth_failed")
        raise GatewayError(resp.status_code, f"Anthropic: {sanitize_provider_error(resp.content, secret)}", "provider_error")

    def guarded(ep: Endpoint, handler):
        async def route(request: Request) -> Response:
            try:
                return await handler(request, ep) if handler is run_metered else await handler(request)
            except GatewayError as err:
                return error_response(ep.fmt, err)
            except Exception:
                log.exception("unexpected gateway error on %s", ep.name)  # traceback only, no bodies or keys
                return error_response(ep.fmt, GatewayError(500, "ShareBox hit an internal error. Try again.", "internal_error"))

        return route

    app.add_api_route("/v1/messages", guarded(MESSAGES, run_metered), methods=["POST"])
    app.add_api_route("/v1/messages/count_tokens", guarded(COUNT_TOKENS, count_tokens), methods=["POST"])
    app.add_api_route("/v1/chat/completions", guarded(CHAT, run_metered), methods=["POST"])
    app.add_api_route("/v1/responses", guarded(RESPONSES, run_metered), methods=["POST"])

    @app.get("/v1/models")
    async def list_models(request: Request) -> Response:
        fmt = ANTHROPIC if ("anthropic-version" in request.headers or "x-api-key" in request.headers) else OPENAI
        try:
            async with new_session() as db:
                g, _ = await _load_grant(db, _guest_key(request))
                _check_active(g)
                linked = [link.provider for link in g.key_links if link.provider_key.status == "active"]
                priced = await priced_models(db, linked)
        except GatewayError as err:
            return error_response(fmt, err)
        allowed = list(g.allowed_models or [])
        if allowed:
            ids: list[tuple[str, str]] = []
            for pattern in allowed:
                if pattern.endswith("*"):
                    ids += [(p, m) for p, m in priced if model_matches(pattern, m)]
                else:
                    owner = next((p for p, m in priced if model_matches(m, pattern)), "sharebox")
                    ids.append((owner, pattern))
        else:
            ids = priced
        seen: set[str] = set()
        data = []
        for provider, model in ids:
            if model in seen:
                continue
            seen.add(model)
            data.append({
                "id": model, "object": "model", "type": "model", "display_name": model,
                "created": 0, "created_at": "2025-01-01T00:00:00Z", "owned_by": provider,
            })
        return JSONResponse({
            "object": "list", "data": data, "has_more": False,
            "first_id": data[0]["id"] if data else None, "last_id": data[-1]["id"] if data else None,
        }, headers={"cache-control": "no-store"})

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.api_route("/v1/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def not_found(rest: str, request: Request) -> Response:
        fmt = ANTHROPIC if "anthropic-version" in request.headers else OPENAI
        return error_response(fmt, GatewayError(404, f"ShareBox doesn't support /v1/{rest}.", "not_found"))

    return app


app = create_app()
