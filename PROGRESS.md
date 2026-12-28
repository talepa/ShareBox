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

## Next
- Milestone 3: gateway (non-streaming). OpenAI-compatible and Anthropic-compatible endpoints, guest-key auth,
  grant checks, reserve → settle, usage records, pricing table, client-shaped errors.

## Known issues / notes
- Windows Smart App Control on the dev machine blocks uv's venv launcher and new compiled wheels. Workarounds are in the README
  (stdlib `venv`, `asyncpg==0.30.0`, run tools as `python -m`).
- Not yet built: rate limits on sign-in and key creation (planned for Milestone 7), email verification and password reset (not in MVP scope).
- Signup returns 409 for an existing email, which reveals that an account exists. Acceptable for the MVP; revisit in hardening.
- Deleting a provider key that a grant uses is allowed, so an owner can kill a leaked key at once. The grant then shows the key as "(deleted)",
  and from Milestone 3 that provider will fail for the guest.
- Allowed models are free text for now. Milestone 3 adds the pricing table, and the form can then offer a picker.
- "Owner gets a notification" currently means a pending-request count on the Sharing page. Live alerts come in Milestone 5.
- Rate limit is stored on the grant; the gateway enforces it from Milestone 3.
