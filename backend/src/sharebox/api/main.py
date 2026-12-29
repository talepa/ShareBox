"""App API (FastAPI). Run: python -m uvicorn sharebox.api.main:app --port 8000"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from sharebox.config import check_production, get_settings
from sharebox.api.routes import auth, dashboard, grants, keys, requests
from sharebox.core import vault
from sharebox.core.security import CSRF_COOKIE, CSRF_HEADER, tokens_match
from sharebox.db import get_engine

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
MAX_BODY_BYTES = 64 * 1024  # every App API body is a small form


@asynccontextmanager
async def lifespan(_: FastAPI):
    check_production(get_settings())
    vault.check_configured()  # refuse to start without a valid master key
    get_engine()
    yield


def create_app() -> FastAPI:
    dev = get_settings().environment != "production"
    app = FastAPI(title="ShareBox App API", lifespan=lifespan, docs_url="/api/docs" if dev else None,
                  openapi_url="/api/openapi.json" if dev else None, redoc_url=None)

    @app.middleware("http")
    async def csrf_and_headers(request: Request, call_next):
        # Bodies must declare a small size; browsers always send Content-Length for these.
        length = request.headers.get("content-length", "0")
        if "transfer-encoding" in request.headers or not length.isdigit() or int(length) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "Request is too large."}, status_code=413)
        # Double-submit CSRF: every state-changing /api call must echo the CSRF cookie in a header.
        if request.method in UNSAFE_METHODS and request.url.path.startswith("/api/"):
            if not tokens_match(request.cookies.get(CSRF_COOKIE), request.headers.get(CSRF_HEADER)):
                return JSONResponse(
                    {"detail": "Missing or invalid CSRF token. Reload the page and try again."},
                    status_code=403,
                )
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        # FastAPI's default 422 echoes the submitted value ("input"), which could be an API key
        # or a password. Return only where the problem is and what it is.
        errors = [
            {"loc": list(e.get("loc", [])), "msg": e.get("msg", "Invalid value"), "type": e.get("type")}
            for e in exc.errors()
        ]
        return JSONResponse({"detail": errors}, status_code=422)

    app.include_router(auth.router)
    app.include_router(keys.router)
    app.include_router(requests.router)
    app.include_router(grants.router)
    app.include_router(dashboard.router)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
