# ShareBox — Milestone 0 plan

Status: **approved 2026-12-28**, with one change: the backend uses **FastAPI** (Python). Postgres-only counters, email + password sign-in, and OpenAI + Anthropic + Google at launch, as recommended.

## 1. Tech stack

| Layer | Choice | Why |
|---|---|---|
| Backend language | **Python 3.13**, managed with **uv** | Your choice of FastAPI. uv pins Python and dependencies in one lockfile. |
| App API | **FastAPI** (`sharebox.api`) | Accounts, provider keys, grants and usage. Pydantic validates every request. |
| Gateway | **FastAPI**, a separate ASGI app (`sharebox.gateway`) in the same Python package | Shares the database models, vault and pricing code with the App API, but runs and scales as its own process. Streams via `StreamingResponse` + `httpx`. |
| Database | **PostgreSQL** + **SQLAlchemy 2 (async, asyncpg)** + **Alembic** | Transactions and row locks give exact budget accounting. Alembic versions the schema. |
| Budget counters | **Postgres only for the MVP** (no Redis) | See section 3. One source of truth and one less service; Redis is added later only if load needs it. |
| Auth | Our own: **argon2** password hashes, server-side sessions (hashed token in Postgres), HTTP-only cookie, double-submit **CSRF** token | Small, auditable and has no third-party auth service. |
| Key encryption | `cryptography`, **AES-256-GCM**, master key in env, key id bound as associated data | Authenticated encryption; a ciphertext can't be moved to another row. Can move to a cloud KMS later. |
| Guest keys | `sk-share-` + 32 random bytes, stored as **SHA-256** | The keys are high-entropy, so a fast hash is safe and allows an indexed lookup on every request. |
| Frontend | **Next.js** (TypeScript), plain CSS | UI only. Proxies `/api/*` to FastAPI so cookies stay same-origin. |
| Tests | **pytest** + `httpx` + `respx`, against a real Postgres test database; a **mock provider** for the gateway | Every acceptance test runs offline and costs nothing. Real-provider smoke tests are opt-in. |
| Local dev | **Docker Compose** for Postgres | Docker is already installed. |
| Deploy | Decided in Milestone 7 | The gateway needs public HTTPS because Cursor calls it from Cursor's servers. Any paid host is your decision. |

## 2. Existing gateway underneath? **No — thin pass-through of our own.**

- **LiteLLM** is a Python service with its own budgets, keys and logging. Running it underneath means a second service, two budget systems that can disagree, and more work to prove that owner keys and bodies are never logged (hard rules 2 and 4).
- We barely need translation. Requests are **routed by format**: Anthropic format (`/v1/messages`) goes to Anthropic, and OpenAI format (`/v1/chat/completions`, `/v1/responses`) goes to OpenAI or to Google through Gemini's OpenAI-compatible endpoint. The body passes through almost unchanged. Only the auth header is swapped, and the usage is read from the response.
- The gateway code that's ours: auth, grant checks, reserve → settle, and usage parsing for each provider (non-streaming and SSE).
- Cross-format translation (OpenAI-format request to a Claude model) stays a later nice-to-have, as the build prompt says.

## 3. Budget safety design (Postgres)

- **Reserve** is a single atomic statement:
  `UPDATE grants SET reserved_usd = reserved_usd + $est WHERE id = $g AND status = 'active' AND now() < ends_at AND spent_usd + reserved_usd + $est <= budget_usd RETURNING …`
  If no row comes back, the request is rejected. Postgres row locking serialises concurrent requests, so 20 parallel requests can never overspend.
- Each reservation is also a row in a `reservations` table with `expires_at`. **Settle** deletes that row and moves the real cost from `reserved_usd` to `spent_usd` in one transaction. A **cleanup job** settles expired reservations at their estimate, so a crashed request never leaves money stuck.
- **Instant revocation:** the gateway reads the grant on every request, with no cache, so revoke and expiry apply to the very next call.
- **Rate limit:** a fixed one-minute window counter in Postgres for each grant.
- **Estimate** = conservative input-token count (character-based, with a margin) + `max_tokens` (or a default cap), × model price. The estimate is clamped so large-context coding tools aren't refused on small budgets. The real usage always settles the final amount.
- Money is stored as **integer micro-dollars**, not floats.

## 4. Folder structure

```
sharebox/
├─ backend/                    Python project (uv)
│  ├─ src/sharebox/
│  │  ├─ config.py             settings from env
│  │  ├─ db.py, models.py      SQLAlchemy engine and tables
│  │  ├─ core/                 vault (encrypt/decrypt), security (passwords, sessions, CSRF), guest keys, pricing
│  │  ├─ providers/            openai, anthropic, google: validate, forward, parse usage (JSON and SSE)
│  │  ├─ api/                  App API (FastAPI): auth, keys, grants, usage
│  │  └─ gateway/              Gateway (FastAPI): /v1/messages, /v1/chat/completions, /v1/responses, /v1/models
│  ├─ alembic/                 migrations
│  └─ tests/                   pytest; mock provider; the 10 acceptance tests from Build_prompt.md §11
├─ frontend/                   Next.js UI: sign-in, dashboards, web chat
├─ docs/                       PLAN.md, architecture.html
├─ docker-compose.yml          Postgres
├─ .env.example                DATABASE_URL, VAULT_MASTER_KEY, provider base URLs
├─ PROGRESS.md
└─ README.md
```

Local ports: frontend `3000`, App API `8000`, gateway `8001`, Postgres `5432`.
