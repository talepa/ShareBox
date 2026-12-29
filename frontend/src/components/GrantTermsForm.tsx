"use client";

import { useEffect, useState } from "react";
import { ApiError, type GrantTerms, type Provider, type ProviderKey } from "@/lib/api";
import { PROVIDER_NAMES } from "@/lib/format";

const DURATIONS = [
  { v: "60", label: "1 hour" },
  { v: "180", label: "3 hours" },
  { v: "1440", label: "1 day" },
  { v: "10080", label: "7 days" },
  { v: "custom", label: "Custom minutes" },
  { v: "until", label: "Until a date and time" },
];

type Props = {
  keys: ProviderKey[];
  submitLabel: string;
  withLabel?: boolean;
  onSubmit: (terms: GrantTerms) => Promise<void>;
  onCancel?: () => void;
};

export default function GrantTermsForm({ keys, submitLabel, withLabel, onSubmit, onCancel }: Props) {
  const providers = Array.from(new Set(keys.map((k) => k.provider))) as Provider[];
  const [budget, setBudget] = useState("5.00");
  const [duration, setDuration] = useState("180");
  const [minutes, setMinutes] = useState("90");
  const [until, setUntil] = useState("");
  const [label, setLabel] = useState("");
  const [models, setModels] = useState("");
  const [rate, setRate] = useState("30");
  // provider -> chosen key id ("" = not allowed). Default: the first provider's first key.
  const [choice, setChoice] = useState<Record<string, string>>(() =>
    providers.length ? { [providers[0]]: keys.find((k) => k.provider === providers[0])!.id } : {},
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Keys may arrive after the form opens: default to the first provider's first key then.
  useEffect(() => {
    if (keys.length && Object.keys(choice).length === 0) {
      setChoice({ [keys[0].provider]: keys[0].id });
    }
  }, [keys, choice]);

  if (keys.length === 0) {
    return <p className="mute">Add a provider key on the Keys page first.</p>;
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const ids = Object.values(choice).filter(Boolean);
    if (!ids.length) return setError("Allow at least one provider.");
    const terms: GrantTerms = {
      budget_usd: budget.trim(),
      provider_key_ids: ids,
      allowed_models: models.split(",").map((m) => m.trim()).filter(Boolean),
      rate_limit_per_min: Number(rate),
    };
    if (duration === "until") {
      if (!until) return setError("Pick an end date and time.");
      terms.ends_at = new Date(until).toISOString();
    } else {
      terms.duration_minutes = Number(duration === "custom" ? minutes : duration);
    }
    if (withLabel) terms.label = label.trim();
    setBusy(true);
    setError(null);
    try {
      await onSubmit(terms);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="terms" onSubmit={submit}>
      {withLabel && (
        <>
          <label htmlFor="t-label">Label (optional)</label>
          <input id="t-label" value={label} onChange={(e) => setLabel(e.target.value)} maxLength={80} placeholder="e.g. Hackathon weekend" />
        </>
      )}
      <div className="two">
        <div>
          <label htmlFor="t-budget">Budget (USD)</label>
          <input id="t-budget" inputMode="decimal" value={budget} onChange={(e) => setBudget(e.target.value)} required />
        </div>
        <div>
          <label htmlFor="t-duration">How long</label>
          <select id="t-duration" value={duration} onChange={(e) => setDuration(e.target.value)}>
            {DURATIONS.map((d) => <option key={d.v} value={d.v}>{d.label}</option>)}
          </select>
        </div>
      </div>
      {duration === "custom" && (
        <>
          <label htmlFor="t-minutes">Minutes</label>
          <input id="t-minutes" type="number" min={5} value={minutes} onChange={(e) => setMinutes(e.target.value)} />
        </>
      )}
      {duration === "until" && (
        <>
          <label htmlFor="t-until">Ends at (your time)</label>
          <input id="t-until" type="datetime-local" value={until} onChange={(e) => setUntil(e.target.value)} />
        </>
      )}

      <fieldset>
        <legend>Providers and which of your keys pays</legend>
        {providers.map((p) => (
          <div key={p} className="provrow">
            <label htmlFor={`t-p-${p}`}>{PROVIDER_NAMES[p]}</label>
            <select id={`t-p-${p}`} value={choice[p] ?? ""} onChange={(e) => setChoice({ ...choice, [p]: e.target.value })}>
              <option value="">Not allowed</option>
              {keys.filter((k) => k.provider === p).map((k) => (
                <option key={k.id} value={k.id}>{k.label} ••••{k.last4}</option>
              ))}
            </select>
          </div>
        ))}
      </fieldset>

      <label htmlFor="t-models">Allowed models (optional)</label>
      <input id="t-models" value={models} onChange={(e) => setModels(e.target.value)} placeholder="Leave empty to allow every model" spellCheck={false} />
      <p className="hint">Comma-separated, e.g. claude-sonnet-5-6, gpt-6.2-sol. A name also covers its dated versions; end with * for a family (claude-sonnet*).</p>

      <label htmlFor="t-rate">Requests per minute</label>
      <input id="t-rate" type="number" min={1} max={600} value={rate} onChange={(e) => setRate(e.target.value)} />

      {error && <p className="error" role="alert">{error}</p>}
      <div className="row">
        <button type="submit" disabled={busy}>{busy ? "Saving…" : submitLabel}</button>
        {onCancel && <button type="button" className="ghost" onClick={onCancel}>Cancel</button>}
      </div>
    </form>
  );
}
