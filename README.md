# ShareBox

Lend someone a capped, time-limited AI budget on your own provider API key, without ever revealing the key.
See [Build_prompt.md](Build_prompt.md) for the full spec, [docs/PLAN.md](docs/PLAN.md) for the stack, and
[docs/architecture.html](docs/architecture.html) for how it fits together.

## Layout

| Folder | What |
|---|---|
| `backend/` | Python 3.13 + FastAPI. App API (`sharebox.api`), gateway (`sharebox.gateway`), mock provider for local runs (`sharebox.devtools.mock_provider`). |
| `frontend/` | Next.js UI. Proxies `/api/*` to the App API. |
| `docker-compose.yml` | Local Postgres (with a separate `sharebox_test` database). |

## First-time setup (Windows, PowerShell)

Needs Docker Desktop, Node 20+, and [uv](https://docs.astral.sh/uv/).

```powershell
# 1. Database
docker compose up -d

# 2. Settings: copy the example and set VAULT_MASTER_KEY
Copy-Item .env.example .env
#   generate a key with:
#   python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"

# 3. Backend
cd backend
uv python install 3.13
& (uv python find 3.13) -m venv .venv      # see note below
uv sync
.\.venv\Scripts\python.exe -m alembic upgrade head

# 4. Frontend
cd ..\frontend
npm install
```

> **Note on Smart App Control:** on this machine Windows Smart App Control blocks the virtual-env
> launcher that `uv venv` creates, and some new compiled wheels. Creating `.venv` with Python's own
> `venv` module (step 3) works, and `asyncpg` is pinned to 0.30.0 for the same reason. Run tools as
> `python -m <tool>` (e.g. `python -m pytest`), not through `.venv\Scripts\<tool>.exe`.

## Run

```powershell
# terminal 1: App API on :8000
cd backend; .\.venv\Scripts\python.exe -m uvicorn sharebox.api.main:app --port 8000 --reload

# terminal 2: gateway on :8001 (what guests' tools call)
cd backend; .\.venv\Scripts\python.exe -m uvicorn sharebox.gateway.main:app --port 8001

# terminal 3: UI on :3000 (or --port 3100 if 3000 is taken)
cd frontend; npx next dev --port 3000
```

Open http://localhost:3000. API docs: http://localhost:8000/api/docs.

**Trying the gateway without spending money:** run the mock provider and point the gateway at it.

```powershell
cd backend; .\.venv\Scripts\python.exe -m uvicorn sharebox.devtools.mock_provider:app --port 8009
# then start the gateway with:
$env:OPENAI_BASE_URL='http://localhost:8009'; $env:ANTHROPIC_BASE_URL='http://localhost:8009'; $env:GOOGLE_BASE_URL='http://localhost:8009'
.\.venv\Scripts\python.exe -m uvicorn sharebox.gateway.main:app --port 8001
```

**Using Claude Code through ShareBox:** set `ANTHROPIC_BASE_URL=http://localhost:8001` and
`ANTHROPIC_AUTH_TOKEN=<guest key>`. OpenAI-compatible tools use the guest key as the API key and
`http://localhost:8001/v1` as the base URL.

**Prices** turn tokens into dollars. The list is `backend/src/sharebox/data/model_prices.json`, checked against
the providers' pricing pages on 2026-12-29. A model with no price is refused. After editing it, run
`python -m sharebox.pricing load`; `python -m sharebox.pricing list` shows what's loaded.

**What the gateway won't pass on:** to keep every request within budget, it refuses content it can't measure (file
links, files or responses stored at the provider), and removes tools the provider runs and bills itself (such as web
search) and higher-priced options (such as priority processing).

**Web chat:** guests open it from **My access**. The gateway must be running. The UI reaches it at
`http://localhost:8001`; set `GATEWAY_ORIGIN` when building or starting the UI if it runs elsewhere.

## Deploy

[docs/DEPLOY.md](docs/DEPLOY.md) covers putting ShareBox on a server with HTTPS (`docker-compose.prod.yml`).

## Test

```powershell
cd backend; .\.venv\Scripts\python.exe -m pytest -q
```

Tests run against the `sharebox_test` Postgres database (Docker must be up). Provider calls are mocked.
