"use client";

import type { Grant } from "@/lib/api";
import { money, PROVIDER_NAMES, span, STATUS_LABEL, timeLeft } from "@/lib/format";

/** Status, budget bar and terms: shared by the owner's and the guest's views. */
export default function GrantSummary({ g, now }: { g: Grant; now: number }) {
  const pct = (n: number) => `${Math.min(100, (n / g.budget_micro) * 100)}%`;
  const time =
    g.status === "pending"
      ? g.duration_seconds
        ? `${span(g.duration_seconds)} once claimed`
        : g.ends_at && `until ${new Date(g.ends_at).toLocaleString()}`
      : g.status === "active" || g.status === "paused"
        ? timeLeft(g.ends_at, now)
        : g.status === "expired" && g.ends_at
          ? `ended ${new Date(g.ends_at).toLocaleString()}`
          : "";

  return (
    <>
      <div className="ghead">
        <span className={`chip ${g.status}`}>{STATUS_LABEL[g.status]}</span>
        {time && <span className="mute">{time}</span>}
      </div>
      <div className="meter" role="img"
        aria-label={`${money(g.spent_micro)} spent, ${money(g.reserved_micro)} in flight, ${money(g.remaining_micro)} left of ${money(g.budget_micro)}`}>
        <div className="sp" style={{ width: pct(g.spent_micro) }} />
        <div className="rs" style={{ width: pct(g.reserved_micro) }} />
      </div>
      <div className="nums">
        <span><b>{money(g.spent_micro)}</b> spent</span>
        <span><b>{money(g.remaining_micro)}</b> left of {money(g.budget_micro)}</span>
      </div>
      <p className="terms-line mute">
        {g.providers.map((p) => PROVIDER_NAMES[p]).join(", ")}
        {" · "}
        {g.allowed_models.length ? g.allowed_models.join(", ") : "any model"}
        {" · "}
        {g.rate_limit_per_min} req/min
      </p>
    </>
  );
}
