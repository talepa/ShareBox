"use client";

import { useCallback, useEffect, useState } from "react";
import AppHeader from "@/components/AppHeader";
import CopyField from "@/components/CopyField";
import GrantSummary from "@/components/GrantSummary";
import GrantTermsForm from "@/components/GrantTermsForm";
import GrantWarning from "@/components/GrantWarning";
import HowStrip from "@/components/HowStrip";
import UsagePanel from "@/components/UsagePanel";
import { api, ApiError, type AccessRequest, type Grant, type GrantTerms, type ProviderKey } from "@/lib/api";
import { money, PROVIDER_NAMES, when } from "@/lib/format";
import { useMe, useNow } from "@/lib/useMe";
import { usePoll } from "@/lib/usePoll";

export default function SharingView() {
  const { user, setUser, error: meError } = useMe();
  const now = useNow();
  const [keys, setKeys] = useState<ProviderKey[]>([]);
  const [requests, setRequests] = useState<AccessRequest[]>([]);
  const [grants, setGrants] = useState<Grant[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [origin, setOrigin] = useState("");

  const [approving, setApproving] = useState<string | null>(null);
  const [inviting, setInviting] = useState(false);
  const [newInvite, setNewInvite] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [k, r, g] = await Promise.all([
        api<ProviderKey[]>("/keys"),
        api<AccessRequest[]>("/requests/incoming"),
        api<Grant[]>("/grants/owned"),
      ]);
      setKeys(k);
      setRequests(r.filter((x) => x.status === "pending"));
      setGrants(g);
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) setError(err instanceof ApiError ? err.message : "Couldn't load.");
    }
  }, []);

  useEffect(() => {
    setOrigin(window.location.origin);
    if (user) load();
  }, [user, load]);

  // Live: spend, status and new requests refresh every 10 s while the tab is visible.
  const refresh = useCallback(async () => {
    try {
      const [r, g] = await Promise.all([api<AccessRequest[]>("/requests/incoming"), api<Grant[]>("/grants/owned")]);
      setRequests(r.filter((x) => x.status === "pending"));
      setGrants(g);
    } catch {}
  }, []);
  usePoll(refresh, 10_000, !!user);

  const active = (grants ?? []).filter((g) => g.status === "active" || g.status === "paused");
  const totals = {
    active: active.length,
    lent: active.reduce((s, g) => s + g.budget_micro, 0),
    spent: (grants ?? []).reduce((s, g) => s + g.spent_micro, 0),
  };

  // The invite link is shown once: forget it when the page is hidden or left.
  useEffect(() => () => setNewInvite(null), []);

  function replace(g: Grant) {
    setGrants((list) => (list ?? []).map((x) => (x.id === g.id ? g : x)));
  }

  async function approve(reqId: string, terms: GrantTerms) {
    const g = await api<Grant>(`/requests/${reqId}/approve`, { method: "POST", body: terms });
    setRequests((r) => r.filter((x) => x.id !== reqId));
    setGrants((list) => [g, ...(list ?? [])]);
    setApproving(null);
  }

  async function decline(reqId: string) {
    try {
      await api(`/requests/${reqId}/decline`, { method: "POST" });
      setRequests((r) => r.filter((x) => x.id !== reqId));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't decline.");
    }
  }

  async function createInvite(terms: GrantTerms) {
    const res = await api<{ grant: Grant; invite_token: string }>("/grants", { method: "POST", body: terms });
    setGrants((list) => [res.grant, ...(list ?? [])]);
    setNewInvite(`${window.location.origin}/invite/${res.invite_token}`);
    setInviting(false);
  }

  function clear() {
    setUser(null);
    setKeys([]);
    setRequests([]);
    setGrants(null);
    setNewInvite(null);
  }

  return (
    <>
      <AppHeader user={user} onSignOut={clear} />
      <main className="wrap page">
        <h1>Sharing</h1>
        <p className="mute">Lend budget on your keys. Guests never see your keys, and you never see their prompts.</p>
        <HowStrip who="owner" />
        {(meError || error) && <p className="error" role="alert">{meError || error}</p>}

        {grants && grants.length > 0 && (
          <dl className="stats overview">
            <div><dt>Active grants</dt><dd>{totals.active}</dd></div>
            <div><dt>Lent on active grants</dt><dd>{money(totals.lent)}</dd></div>
            <div><dt>Spent by guests, all time</dt><dd>{money(totals.spent)}</dd></div>
            <div><dt>Waiting requests</dt><dd>{requests.length}</dd></div>
          </dl>
        )}

        {user && origin && (
          <div className="panel">
            <CopyField label="Your request link: send it to someone who wants access" value={`${origin}/request/${user.handle}`} />
          </div>
        )}

        <section aria-labelledby="req-h">
          <h2 id="req-h">Requests waiting for you {requests.length > 0 && <span className="count">{requests.length}</span>}</h2>
          {requests.length === 0 && <p className="mute">No pending requests.</p>}
          <ul className="list">
            {requests.map((r) => (
              <li key={r.id} className="item">
                <div className="itemhead">
                  <div>
                    <b>{r.guest.name}</b> <span className="mute">@{r.guest.handle} · {when(r.created_at)}</span>
                    {r.note && <p className="note">“{r.note}”</p>}
                  </div>
                  {approving !== r.id && (
                    <div className="row">
                      <button onClick={() => setApproving(r.id)}>Approve…</button>
                      <button className="ghost" onClick={() => decline(r.id)}>Decline</button>
                    </div>
                  )}
                </div>
                {approving === r.id && (
                  <GrantTermsForm keys={keys} submitLabel={`Approve for ${r.guest.name}`}
                    onSubmit={(t) => approve(r.id, t)} onCancel={() => setApproving(null)} />
                )}
              </li>
            ))}
          </ul>
        </section>

        <section aria-labelledby="inv-h">
          <h2 id="inv-h">Invite someone directly</h2>
          {newInvite && (
            <div className="reveal">
              <CopyField label="Invite link (shown once, works for one person)" value={newInvite} />
              <p className="hint">Anyone with this link can claim the grant after signing in. Revoke it below if it leaks.</p>
              <button className="ghost" onClick={() => setNewInvite(null)}>Done</button>
            </div>
          )}
          {!inviting && !newInvite && <button onClick={() => setInviting(true)}>Create an invite link…</button>}
          {inviting && (
            <div className="item">
              <GrantTermsForm keys={keys} withLabel submitLabel="Create invite link"
                onSubmit={createInvite} onCancel={() => setInviting(false)} />
            </div>
          )}
        </section>

        <section aria-labelledby="g-h">
          <h2 id="g-h">Your grants</h2>
          {grants === null && !error && <p className="mute">Loading…</p>}
          {grants?.length === 0 && <p className="mute">Nothing shared yet.</p>}
          <ul className="list">
            {grants?.map((g) => <OwnerGrant key={g.id} g={g} now={now} onChange={replace} />)}
          </ul>
        </section>
      </main>
    </>
  );
}

function OwnerGrant({ g, now, onChange }: { g: Grant; now: number; onChange: (g: Grant) => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [extendMin, setExtendMin] = useState("60");
  const [topup, setTopup] = useState("5.00");
  const [confirmRevoke, setConfirmRevoke] = useState(false);
  const [showUsage, setShowUsage] = useState(false);
  const live = g.status !== "revoked";

  async function act(action: string, body?: unknown) {
    setBusy(action);
    setError(null);
    try {
      onChange(await api<Grant>(`/grants/${g.id}/${action}`, { method: "POST", body }));
      setConfirmRevoke(false);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "That didn't work.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <li className="item">
      <div className="itemhead">
        <div>
          <b>{g.guest ? g.guest.name : g.label || "Invite link"}</b>
          {g.guest && g.label && <span className="mute"> · {g.label}</span>}
        </div>
        {g.keys && (
          <span className="mute small">
            {g.keys.map((k) => `${PROVIDER_NAMES[k.provider]}: ${k.label} ••••${k.last4}${k.deleted ? " (deleted)" : ""}`).join(" · ")}
          </span>
        )}
      </div>
      <GrantSummary g={g} now={now} />
      <GrantWarning g={g} now={now} role="owner" />

      {g.status !== "pending" && (
        <button className="link usage-toggle" aria-expanded={showUsage} onClick={() => setShowUsage((v) => !v)}>
          {showUsage ? "Hide usage" : "Show usage"}
        </button>
      )}
      {showUsage && <UsagePanel grantId={g.id} live={g.status === "active"} />}

      {live && (
        <div className="controls">
          {g.status === "active" && <button className="ghost" disabled={!!busy} onClick={() => act("pause")}>Pause</button>}
          {g.status === "paused" && <button className="ghost" disabled={!!busy} onClick={() => act("resume")}>Resume</button>}
          <div className="inline">
            <select aria-label="Extend by" value={extendMin} onChange={(e) => setExtendMin(e.target.value)}>
              <option value="60">+1 hour</option>
              <option value="360">+6 hours</option>
              <option value="1440">+1 day</option>
              <option value="10080">+7 days</option>
            </select>
            <button className="ghost" disabled={!!busy} onClick={() => act("extend", { add_minutes: Number(extendMin) })}>Extend</button>
          </div>
          <div className="inline">
            <input aria-label="Top up amount in USD" inputMode="decimal" value={topup} onChange={(e) => setTopup(e.target.value)} className="short" />
            <button className="ghost" disabled={!!busy} onClick={() => act("topup", { amount_usd: topup.trim() })}>Top up</button>
          </div>
          {confirmRevoke ? (
            <div className="inline">
              <span className="small">Stop access now?</span>
              <button className="danger" disabled={!!busy} onClick={() => act("revoke")}>Revoke</button>
              <button className="ghost" onClick={() => setConfirmRevoke(false)}>Cancel</button>
            </div>
          ) : (
            <button className="ghost" onClick={() => setConfirmRevoke(true)}>Revoke…</button>
          )}
        </div>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </li>
  );
}
