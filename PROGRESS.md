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

## Next
- Milestone 4: streaming (SSE) for both formats, with correct settlement on normal end, cancel and error.

## Known issues / notes
- Windows Smart App Control on the dev machine blocks uv's venv launcher and new compiled wheels. Workarounds are in the README
  (stdlib `venv`, `asyncpg==0.30.0`, run tools as `python -m`).
- Not yet built: rate limits on sign-in and key creation (planned for Milestone 7), email verification and password reset (not in MVP scope).
- Signup returns 409 for an existing email, which reveals that an account exists. Acceptable for the MVP; revisit in hardening.
- Deleting a provider key that a grant uses is allowed, so an owner can kill a leaked key at once. The grant then shows the key as "(deleted)",
  and the gateway refuses that provider with 403.
- Allowed models are free text; a picker from the price list can come with the dashboards (Milestone 5).
- "Owner gets a notification" currently means a pending-request count on the Sharing page. Live alerts come in Milestone 5.
- **Prices need checking.** The starting price list is from memory of public pricing and has no Claude 5 / newest models yet; models without a price are refused.
- Budget edge cases: if a provider bills more than the worst-case estimate (very unusual text, or server-side tools such as Anthropic web search,
  which are billed per use), the real cost is still charged, so `spent` can pass the budget by that amount. A warning is logged when it happens.
- Requests with `stream: true` are refused with a clear 400 until Milestone 4. Claude Code, Codex and Cursor stream by default, so end-to-end use with them needs Milestone 4.
