# Build Prompt: ShareBox — Share a Capped AI Budget With a Link

> **How to use this file:** Put it in an empty project folder and tell your AI coding agent
> (Claude Code, Codex, Cursor, etc.): *"Read BUILD_PROMPT.md and build this project step by step.
> Start with Milestone 0."*
>
> "ShareBox" is a placeholder name. Replace it everywhere if you pick another.

---

## 1. What we are building

ShareBox lets one person (the **owner**) lend another person (the **guest**) a **limited,
time-boxed AI budget** using the owner's own API keys — without ever revealing those keys.

The guest gets a **guest key** and a **base URL**. They paste these into any AI coding tool
(Claude Code, Codex CLI, Cursor, Cline, Continue, Aider…) or use ShareBox's web chat. Every
request goes through the ShareBox **gateway**, which checks the limits, forwards the request with
the owner's real key, counts the cost, and stops access when the budget or time runs out.

**Example:** Aman lends his friend $5 for 3 hours. The friend sets two values in Claude Code and
keeps coding. At $5 spent or 3 hours passed, the guest key stops working. Aman can revoke it
any time and sees only usage numbers, never the friend's prompts.

## 2. Hard rules (do not break these)

1. **API keys only.** ShareBox shares official provider API keys (OpenAI, Anthropic, Google, etc.).
   It must **never** accept, store, extract, or proxy consumer subscription logins, session
   cookies, or OAuth tokens from Claude Pro/Max, ChatGPT Plus, Cursor Pro, or similar. Sharing
   those breaks provider terms. Show this clearly in the UI when an owner adds a key.
2. **Owner keys are never shown again** after they are saved — not to the owner, not to guests,
   not in logs, not in error messages.
3. **Budgets must never be exceeded**, even with many requests running at once.
4. **Privacy by default:** owners see cost, tokens, model and timestamps per guest — never prompt
   or response content. Do not store prompt/response bodies.
5. **Revocation is instant.** A revoked or expired grant fails the very next request.

## 3. Users and core concepts

| Concept | Meaning |
|---|---|
| **User** | Anyone with an account. One person can be both owner and guest. |
| **Provider key** | An owner's real API key for one provider, stored encrypted. |
| **Grant** | A rule: "Owner lets Guest use these providers/models, up to $X, until time T, at most N requests/min." |
| **Guest key** | A ShareBox-issued key (e.g. `sk-share-…`) tied to one grant. Only works on the ShareBox gateway. Stored as a hash. |
| **Usage record** | One line per request: grant, model, input/output tokens, cost, time, status. |
| **Access request** | A guest asking an owner for a grant. |

Grant statuses: `pending` → `active` → `expired` / `exhausted` / `revoked`.

## 4. Main user flows

**A. Owner sets up**
1. Signs up, adds one or more provider keys (provider, label, key).
2. ShareBox validates the key with a cheap provider call, encrypts it, stores it, shows only the last 4 characters.

**B. Guest asks for access**
1. Guest opens the owner's invite link (or searches by username) and sends a request with an optional note.
2. Owner gets a notification and approves with: budget ($), duration or end time, allowed providers/models, rate limit.
3. Guest receives the guest key **once** (shown once, copyable) plus the base URLs.

**C. Owner can also create a grant directly**, producing a one-time invite link the guest claims after signing in.

**D. Guest uses it**
- In a coding tool via base URL + guest key (setup steps shown in-app, see section 8), or
- In ShareBox's simple web chat.

**E. During and after**
- Both see live: spent / remaining, time left, request count.
- Owner can pause, extend, top up, or revoke.
- Alerts at 80% budget and at expiry (in-app first; email optional).

## 5. Architecture

```
Guest tool / Web chat
        │  guest key + base URL
        ▼
┌──────────────────────┐
│     AI GATEWAY        │  1. authenticate guest key (hash lookup)
│  OpenAI-compatible +  │  2. load grant, check status / time / model / rate limit
│  Anthropic-compatible │  3. RESERVE worst-case cost atomically
│  endpoints            │  4. decrypt owner key, forward to provider, stream back
└─────────┬────────────┘  5. read real usage, SETTLE cost, release the rest
          │               6. write usage record
          ▼
   Provider APIs (OpenAI, Anthropic, Google, …)

Web app (owner dashboard, guest page, web chat) ── uses ── App API ── Database
Key vault (encryption) ── used only by the gateway to decrypt owner keys
```

Parts:
1. **Web app** — sign up/in, owner dashboard, guest page, web chat.
2. **App API** — accounts, provider keys, access requests, grants, usage queries.
3. **Gateway** — the hot path. Can be its own service. An existing open-source gateway (e.g.
   LiteLLM) may be used underneath for provider translation and streaming, but ShareBox's own
   grant/time/budget logic must stay in charge.
4. **Database** — users, provider keys (encrypted), grants, guest keys (hashed), usage records, requests.
5. **Fast counter store** (or careful database transactions) — for atomic budget reservations and rate limits.
6. **Pricing table** — per model input/output price, editable by admin, used to turn tokens into dollars.

## 6. Gateway details (most important part)

### Endpoints to support
- **OpenAI-compatible:** `POST /v1/chat/completions`, `POST /v1/responses`, `GET /v1/models`
  (used by Cursor, Codex CLI, Cline, Continue, Aider, most tools).
- **Anthropic-compatible:** `POST /v1/messages`, `POST /v1/messages/count_tokens` if feasible
  (used by Claude Code).
- Accept the guest key from `Authorization: Bearer …` **and** `x-api-key`.
- **Streaming (SSE) is required.** Coding tools depend on it.
- `GET /v1/models` returns only the models the grant allows.
- Cross-format translation (e.g. OpenAI-format request to a Claude model) is a nice-to-have;
  route by model name to the matching provider first.

### Budget safety: reserve → settle
1. Before forwarding, estimate the **maximum** cost: input tokens (estimate) + `max_tokens`
   (or a sensible default cap if absent) × model prices.
2. Atomically check `spent + reserved + estimate ≤ budget`. If not, reject with a clear error.
   Otherwise add `estimate` to `reserved`.
3. After the response finishes (or the stream ends / is cancelled / errors), read the provider's
   real usage, add the real cost to `spent`, subtract `estimate` from `reserved`.
4. If the provider gives no usage (e.g. stream cut), charge the estimate.
5. Crashed requests must not leave reservations stuck forever — expire stale reservations.

### Errors (return in the format the client expects)
| Case | HTTP | Message idea |
|---|---|---|
| Bad / unknown guest key | 401 | Invalid ShareBox key |
| Grant revoked / expired / exhausted | 403 | "Access ended: budget used up" (etc.) |
| Model not allowed | 403 | List allowed models |
| Rate limit | 429 | Include retry-after |
| Provider error | pass through status, strip any key info |

### Never
- Log owner keys, guest keys, or request/response bodies.
- Forward the guest key to the provider.

## 7. Data model (starting point)

- **users**: id, email, name, created_at
- **provider_keys**: id, owner_id, provider, label, encrypted_key, last4, status, created_at
- **access_requests**: id, guest_id, owner_id, note, status, created_at
- **grants**: id, owner_id, guest_id, budget_usd, spent_usd, reserved_usd, starts_at, ends_at,
  allowed_providers, allowed_models, rate_limit_per_min, status, created_at
- **guest_keys**: id, grant_id, key_hash, prefix, created_at, revoked_at
- **usage_records**: id, grant_id, provider, model, input_tokens, output_tokens, cost_usd,
  status, latency_ms, created_at
- **model_prices**: provider, model, input_per_million, output_per_million, updated_at

## 8. In-app setup instructions to show guests

Generate these with the guest's real base URL and key filled in, each with a copy button.

**Claude Code**
```
ANTHROPIC_BASE_URL=https://<host>
ANTHROPIC_AUTH_TOKEN=<guest key>
```
Then `claude --continue` to resume the last conversation.

**Codex CLI** (`~/.codex/config.toml`; confirm field names against current Codex docs)
```toml
model_provider = "sharebox"

[model_providers.sharebox]
name = "ShareBox"
base_url = "https://<host>/v1"
env_key = "SHAREBOX_KEY"
```

**Cursor:** Settings → Models → paste guest key as OpenAI API key → enable "Override OpenAI
Base URL" → `https://<host>/v1`. Note: Cursor's own features (e.g. Tab autocomplete) still use
the Cursor plan, and the gateway must be publicly reachable because Cursor calls it from its servers.

**Any other tool:** API key = guest key, base URL = `https://<host>/v1`.

## 9. Security checklist

- Encrypt provider keys at rest with a key kept outside the database (env/secret manager).
  Decrypt only inside the gateway, only in memory.
- Store guest keys as hashes; show the full key once.
- HTTPS everywhere. Secure, HTTP-only session cookies. CSRF protection on the web app.
- Rate-limit sign-in, key creation and request endpoints.
- Every API query checks ownership (an owner sees only their own keys/grants; a guest only their grants).
- Audit log for owner actions: key added/removed, grant created/changed/revoked.
- Secrets never committed to git; provide `.env.example`.

## 10. Milestones

Do them in order. At the end of each, run the app, run the tests, and summarize what works.

**Milestone 0 — Plan (no code yet)**
Propose the tech stack and folder structure with short reasons, and whether to use an existing
gateway underneath. **Wait for my approval before writing code.**

**Milestone 1 — Accounts & keys**
Sign up/in, add/validate/delete provider keys, encrypted storage, last-4 display.

**Milestone 2 — Grants & guest keys**
Access requests, approve with budget/time/models/rate limit, invite links, guest key issued once,
pause/extend/revoke.

**Milestone 3 — Gateway (non-streaming)**
OpenAI-compatible and Anthropic-compatible endpoints, auth, grant checks, reserve → settle,
usage records, error formats.

**Milestone 4 — Streaming**
SSE for both formats, correct settlement on normal end, cancel and error.

**Milestone 5 — Dashboards**
Owner: keys, grants, live usage per guest, revoke button, alerts at 80%/expiry.
Guest: my access, remaining budget/time, setup instructions for each tool.

**Milestone 6 — Web chat**
Simple chat page for guests using the same gateway (model picker limited to allowed models).

**Milestone 7 — Hardening & deploy**
Security checklist, rate limits, stale-reservation cleanup, deploy guide, README.

## 11. Acceptance tests (must pass before calling the MVP done)

1. A guest with a $1 grant cannot spend more than $1, even when firing 20 parallel requests.
2. A revoked grant fails the next request within 1 second.
3. An expired grant fails even if budget remains.
4. A disallowed model returns 403 and is absent from `/v1/models`.
5. Claude Code works end-to-end through the gateway with streaming.
6. An OpenAI-compatible tool (e.g. Cursor or Codex CLI) works end-to-end with streaming.
7. Owner keys never appear in any API response, log line, or error.
8. A cancelled stream is billed for actual usage (or the estimate if usage is unknown) and its reservation is released.
9. An owner cannot see or modify another owner's keys or grants; a guest cannot see other guests' grants.
10. No prompt or response content is stored in the database.

## 12. Not in the MVP

- Payments between users / paying owners back
- Teams and group budgets
- Recurring monthly budgets
- Mobile apps
- Email notifications (in-app first)

## 13. How to work

- Keep changes small, one milestone at a time; write tests alongside the code.
- Ask me before: picking the stack, adding paid services, or changing the hard rules in section 2.
- Keep a short `PROGRESS.md` updated with what's done, what's next, and known issues.
