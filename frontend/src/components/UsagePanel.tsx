"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Usage } from "@/lib/api";
import { money } from "@/lib/format";
import { usePoll } from "@/lib/usePoll";

const STATUS: Record<string, string> = {
  ok: "OK",
  cancelled: "Cancelled",
  provider_error: "Provider error",
  upstream_failed: "Failed",
  stream_error: "Cut off",
  incomplete: "Incomplete",
  stale: "Timed out",
};

/** Time for today's requests; date and time for older ones. */
function stamp(iso: string): string {
  const d = new Date(iso);
  const time = d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return d.toDateString() === new Date().toDateString() ? time : `${d.toLocaleDateString(undefined, { month: "short", day: "numeric" })}, ${time}`;
}

const tokens = (n: number) => (n >= 10_000 ? `${(n / 1000).toFixed(n >= 100_000 ? 0 : 1)}k` : n.toLocaleString());

/** Live usage of one grant: totals, per model, recent requests. Numbers only; ShareBox keeps no content. */
export default function UsagePanel({ grantId, live }: { grantId: string; live: boolean }) {
  const [u, setU] = useState<Usage | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setU(await api<Usage>(`/grants/${grantId}/usage`));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't load usage.");
    }
  }, [grantId]);

  useEffect(() => {
    load();
  }, [load]);
  usePoll(load, 5000, live);

  if (error) return <p className="error">{error}</p>;
  if (!u) return <p className="mute small">Loading usage…</p>;
  if (u.requests === 0) return <p className="mute small usage">No requests yet.</p>;

  return (
    <div className="usage">
      <dl className="stats">
        <div><dt>Requests</dt><dd>{u.requests.toLocaleString()}</dd></div>
        <div><dt>Tokens in</dt><dd>{tokens(u.input_tokens)}</dd></div>
        <div><dt>Tokens out</dt><dd>{tokens(u.output_tokens)}</dd></div>
        <div><dt>Cost</dt><dd>{money(u.cost_micro)}</dd></div>
      </dl>

      {u.by_model.length > 1 && (
        <div className="scroll">
          <table className="tbl">
            <caption>By model</caption>
            <thead><tr><th>Model</th><th className="n">Requests</th><th className="n">In</th><th className="n">Out</th><th className="n">Cost</th></tr></thead>
            <tbody>
              {u.by_model.map((m) => (
                <tr key={m.model}>
                  <td className="mono">{m.model}</td><td className="n">{m.requests}</td><td className="n">{tokens(m.input_tokens)}</td>
                  <td className="n">{tokens(m.output_tokens)}</td><td className="n">{money(m.cost_micro)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="scroll">
        <table className="tbl">
          <caption>Recent requests {live && <span className="mute small">· updates every 5 s</span>}</caption>
          <thead><tr><th>Time</th><th>Model</th><th className="n">In</th><th className="n">Out</th><th className="n">Cost</th><th>Status</th></tr></thead>
          <tbody>
            {u.recent.map((r, i) => (
              <tr key={i}>
                <td>{stamp(r.created_at)}</td>
                <td className="mono">{r.model}</td>
                <td className="n">{tokens(r.input_tokens)}</td>
                <td className="n">{tokens(r.output_tokens)}</td>
                <td className="n">{money(r.cost_micro)}</td>
                <td className={r.status === "ok" ? "" : "mute"}>{STATUS[r.status] ?? r.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="hint">Only numbers are recorded. ShareBox never stores prompts or answers.</p>
    </div>
  );
}
