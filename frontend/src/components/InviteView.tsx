"use client";

import { useRouter } from "next/navigation";
import AuthShell from "@/components/AuthShell";
import { useEffect, useState } from "react";
import { api, ApiError, type InvitePreview } from "@/lib/api";
import { money, PROVIDER_NAMES, span, STATUS_LABEL } from "@/lib/format";
import { useMe } from "@/lib/useMe";

export default function InviteView({ token }: { token: string }) {
  const router = useRouter();
  const { user } = useMe();
  const [inv, setInv] = useState<InvitePreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!user) return;
    api<InvitePreview>(`/invites/${encodeURIComponent(token)}`)
      .then(setInv)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Couldn't load the invite."));
  }, [user, token]);

  async function claim() {
    setBusy(true);
    setError(null);
    try {
      await api(`/invites/${encodeURIComponent(token)}/claim`, { method: "POST" });
      router.push("/access");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't accept the invite.");
      setBusy(false);
    }
  }

  const isOwner = inv && user && inv.owner.id === user.id;
  const length = inv?.duration_seconds
    ? `${span(inv.duration_seconds)}, starting when you accept`
    : inv?.ends_at && `until ${new Date(inv.ends_at).toLocaleString()}`;

  return (
    <AuthShell
      title="You've been lent some AI budget"
      text="Accept the invite to get your own ShareBox key. It works in your usual coding tools until the budget or the time runs out."
    >
      {!inv && !error && <p className="mute">Loading…</p>}
      {error && !inv && <p className="error" role="alert">{error}</p>}
      {inv && (
        <>
          <h1>{inv.owner.name} is lending you {money(inv.budget_micro)}</h1>
          {inv.label && <p className="mute">{inv.label}</p>}
          <dl className="facts">
            <dt>How long</dt><dd>{length}</dd>
            <dt>Providers</dt><dd>{inv.providers.map((p) => PROVIDER_NAMES[p]).join(", ")}</dd>
            <dt>Models</dt><dd>{inv.allowed_models.length ? inv.allowed_models.join(", ") : "Any"}</dd>
            <dt>Rate limit</dt><dd>{inv.rate_limit_per_min} requests per minute</dd>
          </dl>
          {inv.status !== "pending" ? (
            <p className="error">This invite can&apos;t be used: {STATUS_LABEL[inv.status].toLowerCase()}.</p>
          ) : isOwner ? (
            <p className="mute">This is your own invite. Send the link to your guest.</p>
          ) : (
            <>
              <p className="hint">{inv.owner.name} will see your costs and token counts, never your prompts or responses.</p>
              {error && <p className="error" role="alert">{error}</p>}
              <button onClick={claim} disabled={busy} style={{ width: "100%", marginTop: 16 }}>
                {busy ? "Accepting…" : "Accept invite"}
              </button>
            </>
          )}
        </>
      )}
    </AuthShell>
  );
}
