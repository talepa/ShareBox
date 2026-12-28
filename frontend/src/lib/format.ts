import type { GrantStatus, Provider } from "./api";

export const PROVIDER_NAMES: Record<Provider, string> = {
  anthropic: "Anthropic",
  openai: "OpenAI",
  google: "Google",
};

export function money(micro: number): string {
  const usd = micro / 1_000_000;
  return usd.toLocaleString(undefined, {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: usd > 0 && usd < 0.01 ? 4 : 2,
  });
}

export function span(seconds: number): string {
  const m = Math.round(seconds / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const rm = m % 60;
  if (h < 48) return rm ? `${h} h ${rm} min` : `${h} h`;
  const d = Math.floor(h / 24);
  const rh = h % 24;
  return rh ? `${d} days ${rh} h` : `${d} days`;
}

export function timeLeft(endsAt: string | null, now: number): string {
  if (!endsAt || !now) return "";
  const s = (new Date(endsAt).getTime() - now) / 1000;
  return s <= 0 ? "time's up" : `${span(s)} left`;
}

export function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export const STATUS_LABEL: Record<GrantStatus, string> = {
  pending: "Invite not claimed",
  active: "Active",
  paused: "Paused",
  expired: "Expired",
  exhausted: "Budget used up",
  revoked: "Revoked",
};

/** Same-site path to go back to after signing in (never an absolute or protocol-relative URL). */
export function safeReturnPath(p: string | null): string | null {
  return p && p.startsWith("/") && !p.startsWith("//") ? p : null;
}
