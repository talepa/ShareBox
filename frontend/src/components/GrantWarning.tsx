import type { Grant } from "@/lib/api";

/** One plain line when a live grant is close to its budget or time limit. */
export default function GrantWarning({ g, now, role }: { g: Grant; now: number; role: "owner" | "guest" }) {
  if (g.status !== "active" && g.status !== "paused") return null;
  const usedPct = g.budget_micro ? (g.spent_micro / g.budget_micro) * 100 : 0;
  let timePct = 0;
  if (now && g.starts_at && g.ends_at) {
    const start = new Date(g.starts_at).getTime();
    const end = new Date(g.ends_at).getTime();
    timePct = end > start ? ((now - start) / (end - start)) * 100 : 0;
  }
  const parts: string[] = [];
  if (usedPct >= 80) parts.push(`${Math.floor(usedPct)}% of the budget used`);
  if (timePct >= 80) parts.push(`${Math.floor(timePct)}% of the time gone`);
  if (!parts.length) return null;
  const hint = role === "owner" ? "Top up or extend if they need more." : `Ask ${g.owner.name} if you need more.`;
  return <p className="warn">{parts.join(" · ")}. {hint}</p>;
}
