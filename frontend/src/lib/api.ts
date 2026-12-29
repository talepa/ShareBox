// Small client for the FastAPI App API (proxied at /api by next.config.ts).

export type User = { id: string; email: string; name: string; handle: string };
export type Person = { id: string; name: string; handle: string };
export type GrantStatus = "pending" | "active" | "paused" | "expired" | "exhausted" | "revoked";
export type Grant = {
  id: string;
  role: "owner" | "guest";
  label: string;
  status: GrantStatus;
  owner: Person;
  guest: Person | null;
  budget_micro: number;
  spent_micro: number;
  reserved_micro: number;
  remaining_micro: number;
  starts_at: string | null;
  ends_at: string | null;
  duration_seconds: number | null;
  providers: Provider[];
  keys: { provider: Provider; label: string; last4: string; deleted: boolean }[] | null;
  allowed_models: string[];
  rate_limit_per_min: number;
  guest_key_prefix: string | null;
  invite_expires_at: string | null;
  created_at: string;
};
export type AccessRequest = {
  id: string;
  status: "pending" | "approved" | "declined" | "cancelled";
  note: string;
  guest: Person;
  owner: Person;
  grant_id: string | null;
  created_at: string;
  decided_at: string | null;
};
export type InvitePreview = {
  owner: Person;
  label: string;
  status: GrantStatus;
  budget_micro: number;
  duration_seconds: number | null;
  ends_at: string | null;
  providers: Provider[];
  allowed_models: string[];
  rate_limit_per_min: number;
  invite_expires_at: string | null;
};
export type GuestKey = { key: string; prefix: string; anthropic_base_url: string; openai_base_url: string };
export type GrantTerms = {
  budget_usd: string;
  duration_minutes?: number;
  ends_at?: string;
  provider_key_ids: string[];
  allowed_models: string[];
  rate_limit_per_min: number;
  label?: string;
};
export type Provider = "openai" | "anthropic" | "google";
export type ProviderKey = {
  id: string;
  provider: Provider;
  label: string;
  last4: string;
  status: string;
  created_at: string;
};

export type Meta = { gateway_url: string; openai_base_url: string };
export type UsageRow = {
  created_at: string;
  provider: Provider;
  model: string;
  endpoint: string;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cost_micro: number;
  status: string;
  latency_ms: number | null;
};
export type Usage = {
  requests: number;
  input_tokens: number;
  output_tokens: number;
  cost_micro: number;
  last_request_at: string | null;
  by_model: { model: string; requests: number; input_tokens: number; output_tokens: number; cost_micro: number }[];
  recent: UsageRow[];
};
export type Alert = {
  id: string;
  grant_id: string;
  kind: string;
  role: "owner" | "guest";
  title: string;
  text: string;
  created_at: string;
  read: boolean;
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

function readCookie(name: string): string | null {
  const m = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return m ? decodeURIComponent(m[1]) : null;
}

async function csrfToken(): Promise<string> {
  const existing = readCookie("sb_csrf");
  if (existing) return existing;
  const r = await fetch("/api/auth/csrf", { credentials: "same-origin" });
  const body = await r.json();
  return body.csrf_token as string;
}

function messageFrom(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((e: { loc?: string[]; msg?: string }) => {
        const field = e.loc?.[e.loc.length - 1];
        const msg = (e.msg ?? "Invalid value").replace(/^Value error, /, "");
        return field && field !== "body" ? `${field}: ${msg}` : msg;
      })
      .join(" ");
  }
  return status >= 500 ? "Something went wrong. Try again." : `Request failed (${status}).`;
}

export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = init.method ?? "GET";
  const headers: Record<string, string> = {};
  if (init.body !== undefined) headers["content-type"] = "application/json";
  if (method !== "GET") headers["x-csrf-token"] = await csrfToken();

  let r: Response;
  try {
    r = await fetch(`/api${path}`, {
      method,
      headers,
      credentials: "same-origin",
      body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
    });
  } catch {
    throw new ApiError(0, "Can't reach the ShareBox server.");
  }
  if (r.status === 204) return undefined as T;
  const body = await r.json().catch(() => null);
  if (!r.ok) throw new ApiError(r.status, messageFrom(body, r.status));
  return body as T;
}
