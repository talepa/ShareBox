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

## Next
- Milestone 2: access requests, grants (budget / time / models / rate limit), invite links, guest keys shown once,
  pause / extend / revoke.

## Known issues / notes
- Windows Smart App Control on the dev machine blocks uv's venv launcher and new compiled wheels. Workarounds are in the README
  (stdlib `venv`, `asyncpg==0.30.0`, run tools as `python -m`).
- Not yet built: rate limits on sign-in and key creation (planned for Milestone 7), email verification and password reset (not in MVP scope).
- Signup returns 409 for an existing email, which reveals that an account exists. Acceptable for the MVP; revisit in hardening.
