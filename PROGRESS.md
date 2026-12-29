# Progress

## Done

### Milestone 0 — Plan (2026-12-28)
- Approved with one change: FastAPI (Python) backend. See [docs/PLAN.md](docs/PLAN.md) and [docs/architecture.html](docs/architecture.html).

### Milestone 1 — Accounts & keys (2026-12-28)
- **Accounts:** sign up, sign in, sign out, `/api/auth/me`. Passwords hashed with argon2; server-side sessions
  (only a SHA-256 of the cookie token is stored); HTTP-only `SameSite=Lax` session cookie; double-submit CSRF
  on every state-changing `/api` call; the CSRF token rotates at sign-in.
- **Provider keys:** add, list, delete (OpenAI, Anthropic, Google).
  - Format check refuses subscription and OAuth tokens (`sk-ant-oat…`, ChatGPT JWTs, `ya29.…`) and admin keys (hard rule 1), with the reason shown in the UI.
  - Live validation with one read-only "list models" call. The provider's response body is never passed back, because it can echo the key.
  - AES-256-GCM encryption with the master key from env; the row id is bound as associated data. Only the last 4 characters are shown.
  - Delete wipes the ciphertext and keeps the row for the audit trail.
  - Ownership checks on every query: another user's key returns 404.
- **Audit log:** key added and key deleted.
- **Hard rule 2 guard:** a custom 422 handler that never echoes submitted values (FastAPI's default would echo the key or password).
- **UI** (Next.js): landing, sign-up, sign-in and keys pages, with the "API keys only" notice.
- **Tests:** 46 backend tests passing (vault, format rules, live-validation mapping, auth, CSRF, key lifecycle,
  ownership, and no key in responses, errors, logs or audit rows). End-to-end smoke through the Next.js proxy passed,
  including a live call to Anthropic that rejected a fake key.

### Milestone 2 — Grants & guest keys (2026-12-28)
- **Handles:** every user gets a public handle (e.g. `aman-3f9c2a`) for their request link `/request/<handle>`. Emails are never shown to other users.
- **Access requests:** a guest asks an owner (optional note). The owner approves with terms or declines; the guest can cancel. One open request per pair.
- **Grant terms:** budget in USD (stored as integer micro-dollars), duration or fixed end time, which owner key serves each provider
  (one per provider), optional model allow-list, and a requests-per-minute limit.
- **Invite links:** the owner creates a grant directly and gets a one-time `/invite/inv_…` link (only its hash is stored; it expires after 7 days).
  The guest previews and accepts after signing in, and the clock starts at acceptance.
- **Guest keys:** `sk-share-…`, issued **only to the guest** and shown once. Only the SHA-256 is stored. Issuing again revokes the old key.
  The owner can't fetch it.
- **Owner controls:** pause and resume, extend (also revives an expired grant), top up (also revives an exhausted grant), revoke.
  Revoke is final and revokes every guest key. Every action is in the audit log.
- **Status:** stored as pending, active, paused or revoked. `expired` and `exhausted` are worked out at read time from the end time and spent vs budget,
  so they can't lag behind the clock.
- **Visibility:** a grant is visible only to its owner and its guest, and anyone else gets 404. The guest never sees which of the owner's keys are used.
- **UI:** Sharing page (request link, pending requests with the approve form, invite creation, grants with budget bar and controls),
  My access page (grants, get or replace key, ask for access, my requests), request-link and invite pages. Sign-in returns you to the page you came from.
- **Tests:** 72 backend tests passing (26 new). End-to-end smoke of the whole flow through the Next.js proxy passed (18 checks), plus a browser walk-through
  of owner and guest.

### Milestone 3 — Gateway, non-streaming (2026-12-28)
- **Gateway** (`sharebox.gateway`, port 8001), a separate FastAPI app:
  - Anthropic format: `POST /v1/messages`, `POST /v1/messages/count_tokens` (free, but still checks grant, model and rate limit).
  - OpenAI format: `POST /v1/chat/completions` (routed by model to OpenAI, Anthropic's or Gemini's OpenAI-compatible endpoint), `POST /v1/responses` (OpenAI).
  - `GET /v1/models` lists only what the grant allows, in a shape both OpenAI and Anthropic clients accept.
  - The guest key is accepted from `Authorization: Bearer` or `x-api-key`.
- **Every request:**
  - Guest-key hash lookup, then the grant is read fresh (no cache), so revoke, pause and expiry apply to the very next request.
  - Model allow-list check (a name also covers its dated versions; `*` for families), then provider and owner-key check, then the per-minute rate limit (429 with `Retry-After`).
  - **Reserve → settle:** the worst case is estimated input (over-counted on purpose) plus the output cap.
    One conditional `UPDATE` reserves it only if `spent + reserved + estimate ≤ budget`. After the answer, the real cost from the provider's usage
    (including cache reads and writes) is charged and the rest released, in one transaction with the usage record.
  - A missing output cap is added (default 4096). When the worst case doesn't fit, the cap is lowered to fit (header `x-sharebox-output-cap`),
    but not below 512 tokens; below that the request is refused with a clear message.
  - No usage in the response, or a timeout after sending: the estimate is charged. Connection never made, or provider error: nothing charged.
- **Stale reservations:** a cleanup loop every 30 s charges and releases reservations older than the upstream timeout + 2 min (crashed requests).
- **Errors** come in the client's format (Anthropic `{"type":"error",…}` or OpenAI `{"error":{…}}`). Provider errors keep their status, with key-like strings scrubbed.
  A provider rejecting the owner's key becomes 502 "ask the owner", so the guest doesn't think their own key is wrong.
- **Pricing table** (`model_prices`, micro-dollars per million tokens, cache rates, long-context rates). Seeded by the migration; CLI `python -m sharebox.pricing load|list`.
- **Usage records:** tokens, cost, estimate, status, HTTP status and latency. Numbers only, never content.
- **Mock provider** (`sharebox.devtools.mock_provider`) for tests and local runs.
- **Tests:** 112 backend tests passing (40 new), including acceptance tests 1 (20 parallel requests on $1), 2 (revoke via the API blocks the next request in under 1 s),
  3 (expired with budget left), 4 (disallowed model: 403 and absent from `/v1/models`), and 7 and 10 (no key, prompt or answer anywhere in the database).
  A live smoke through the running App API, gateway and mock provider passed (8 checks); the gateway log holds no keys or content.

### Milestone 4 — Streaming (2026-12-28)
- **SSE relay** for `/v1/messages`, `/v1/chat/completions` (OpenAI, Anthropic- and Gemini-compatible) and `/v1/responses`. Events are passed on
  byte for byte as they arrive; a separate reader task reads the provider and watches the events for usage. Content is only measured, never kept.
- **OpenAI-format usage:** the gateway adds `stream_options.include_usage` so the provider reports usage at the end, and drops that extra chunk
  if the client didn't ask for it.
- **Settlement:**
  - Normal end: the provider's real usage. The response ends only once it is settled.
  - Client hangs up, Anthropic format: the provider stream is stopped at once; charged input from `message_start` plus output measured from the text so far.
  - Client hangs up, OpenAI format (usage only comes at the end): the gateway reads the rest of the stream (bounded by the output cap and timeout) to charge the real usage.
  - Stream breaks: Anthropic charges usage so far as above; OpenAI format, with no usage, charges the reservation.
  - Ends without usage: charges the reservation. Provider refuses before streaming: a normal error, nothing charged.
  - An estimate is never above the reservation, and nothing stays reserved in any case (the cleanup job remains the backstop for crashes).
- **Errors:** any unexpected error now comes back as a 500 in the client's format.
- **Bug found with real Claude Code and fixed:** tool schemas with a property named `type` crashed the size estimate. `?beta=true` is now forwarded to Anthropic.
- **Tests:** 125 backend tests passing (13 new), including acceptance test 8 (cancelled stream billed for usage so far, reservation released) and 20 parallel streams on $1.
  Streaming tests use a transport that delivers chunks as they arrive and simulates hang-ups (`sharebox.devtools.asgi_stream`).
- **Real clients:** Claude Code (`claude -p`, isolated config, `ANTHROPIC_BASE_URL` + `ANTHROPIC_AUTH_TOKEN` = guest key) completed a streamed request
  through the gateway (to the mock provider). Raw socket checks of both formats and a mid-stream hang-up passed.

### Milestone 5 — Dashboards (2026-12-29)
- **Owner (Sharing page):** a summary row (active grants, amount lent, spent by guests, waiting requests). Grants and requests refresh every 10 s
  while the tab is visible. Each grant has **Show usage**: totals, a per-model table and the last 50 requests (time, model, tokens, cost, status),
  refreshing every 5 s while the grant is active. A plain warning line appears at 80% of the budget or the time. Pause, extend, top up and revoke stay on each card.
- **Alerts:** an Alerts menu in the header with an unread count (checked every 30 s). Alerts: budget 80% and used up, time 80% and up (owner and guest),
  and revoked (guest). They are created from the grant's current numbers when alerts are loaded, so no background job is needed; one per user, grant and kind.
  Top-up and extend clear the matching alerts so they can fire again. Opening the menu marks them read.
- **Guest (My access page):** live balance and time left (10 s refresh), the same warning line, **Show my usage**, and **How to connect your tool**: tabs for
  Claude Code (macOS/Linux and PowerShell), Codex CLI (`config.toml` with `wire_api = "responses"`), Cursor (steps) and other OpenAI-compatible tools, each with
  copy buttons and the real base URL. When a key is issued, the guide appears in the reveal box with the key filled in.
- **API:** `GET /api/grants/{id}/usage` (owner or guest only, else 404), `GET /api/notifications`, `POST /api/notifications/read`, `GET /api/meta` (gateway URLs).
- **Tests:** 130 backend tests passing (5 new: usage visibility and aggregates with no content, alert generation for both sides, no duplicates, mark-read,
  re-arming on top-up and extend, revoke alert). Browser check of the owner's usage view, the guest's setup guide, the key reveal and the alerts menu.

### Milestone 6 — Web chat (2026-12-29)
- `/chat/<grant id>`: guests chat in the browser through the same gateway, so budget, rate limit, allowed models and
  usage records all apply. The model picker comes from the gateway's `/v1/models`, so it lists allowed models only.
- `POST /api/grants/{id}/web-key` issues a separate short-lived guest key (12 h, `WEB_KEY_TTL_HOURS`). The page keeps it
  in memory only. It doesn't replace the guest's tool key, and revoking the grant revokes it too.
- The conversation lives only in the page and is never stored.
- The UI proxies `/gw/*` to the gateway (`GATEWAY_ORIGIN`, default `http://localhost:8001`).
- Streams are sent with `Cache-Control: no-transform`; without it Next.js compression held back the whole reply.
- Stop ends the reply on screen, but the full reply is charged (chat-format streams are read to the end for exact usage).

### Milestone 7 — Hardening & deploy (2026-12-29)
- **Rate limits** on sign-in, sign-up, adding keys, access requests, invites and guest keys. Counted in Postgres before the work they
  guard; emails and addresses are stored only as hashes.
- **Production checks:** with `ENVIRONMENT=production` the API and gateway refuse to start with insecure cookies, a non-HTTPS gateway or
  provider URL, or the development database password. API docs are off.
- **Gateway:** checks the guest key before reading the body, and caps bodies that don't declare a size.
- **Budget gaps closed:** long-kept cache writes (Anthropic 1h, OpenAI 12h) are priced; disguised or unbroken text is counted in full; PDFs get a
  cautious allowance; conflicting output limits become one; higher-priced tiers and provider-run tools are removed; content the gateway
  can't measure is refused (`gateway/bounds.py`).
- **Logs:** database errors no longer print values. Access logs are off in production because invite links carry a token.
- **UI:** Content-Security-Policy and related headers.
- **Prices** refreshed from the providers' pages; retired models removed (migration `5d47093e4240`).
- **Deployment:** Docker images, `docker-compose.prod.yml` with Caddy, and `docs/DEPLOY.md`.
- **Tests:** 166 backend tests. The production stack was run locally over HTTPS with a mock provider: streaming, 20 parallel requests, limits, log
  check, backup and restore, and the real Codex CLI and Claude Code.

### Acceptance tests
| # | Test | Status |
|---|---|---|
| 1 | $1 grant, 20 parallel requests | Pass |
| 2 | Revoke blocks the next request within 1 s | Pass |
| 3 | Expired grant fails with budget left | Pass |
| 4 | Disallowed model: 403 and not listed | Pass |
| 5 | Claude Code end to end, streaming | Pass with the mock provider; real provider not tried |
| 6 | OpenAI-compatible tool end to end, streaming | Pass with Codex CLI and the mock provider; Cursor not tried |
| 7 | Owner keys never in responses, logs or errors | Pass |
| 8 | Cancelled stream billed and released | Pass |
| 9 | No access to other people's keys or grants | Pass, on every route that takes an id |
| 10 | No prompt or response content stored | Pass |

## Next
- Deploy to a server, then make one paid check per provider and compare the cost with the provider's usage page.

## Known issues / notes
- Windows Smart App Control on the dev machine blocks uv's venv launcher and new compiled wheels. Workarounds are in the README
  (stdlib `venv`, `asyncpg==0.30.0`, run tools as `python -m`).
- Deleting a provider key that a grant uses is allowed, so an owner can kill a leaked key at once. The grant then shows the key as "(deleted)",
  and the gateway refuses that provider with 403.
- Alerts are in-app only (no email, which is out of MVP scope). New access requests show as a count on the Sharing page, not as an alert.
- Codex CLI now accepts only `wire_api = "responses"`, which ShareBox serves for OpenAI models only, so Codex through ShareBox works with OpenAI models only.
- A revoke during a long stream lets that stream finish (its cost is already reserved); the next request fails.
- No real provider has been called through ShareBox yet, and Cursor hasn't been tried (it needs a public URL).
- **Prices go out of date.** Update the list when providers change prices. Announced rises for Gemini 3.6/3.8 Flash (2027-01-01) and Gemini 4
  cache writes (2027-01-12) are already applied. Gemini 2.5 Flash-Lite's price came from a page summary and should be double-checked.
- Input is estimated at 2.5 bytes per token. Unusual text (e.g. random characters) can use more, so one round of requests can end slightly over
  budget; the real cost is charged, a warning is logged, and the grant then stops.
- OpenAI chat requests on models with cache-write pricing are charged the write rate (1.25x) for uncached input, because it isn't confirmed that
  the provider reports cache writes there.
- No email verification or password reset (not in MVP scope). Sign-up says when an email already has an account.
- The vault master key can't be rotated in place.
