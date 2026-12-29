"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import AppHeader from "@/components/AppHeader";
import CopyField from "@/components/CopyField";
import GrantSummary from "@/components/GrantSummary";
import GrantWarning from "@/components/GrantWarning";
import HowStrip from "@/components/HowStrip";
import SetupGuide from "@/components/SetupGuide";
import UsagePanel from "@/components/UsagePanel";
import { api, ApiError, type AccessRequest, type Grant, type GuestKey } from "@/lib/api";
import { when } from "@/lib/format";
import { useMe, useNow } from "@/lib/useMe";
import { usePoll } from "@/lib/usePoll";

export default function AccessView() {
  const { user, setUser, error: meError } = useMe();
  const now = useNow();
  const [grants, setGrants] = useState<Grant[] | null>(null);
  const [requests, setRequests] = useState<AccessRequest[]>([]);
  const [error, setError] = useState<string | null>(null);

  const [handle, setHandle] = useState("");
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const [sendMsg, setSendMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(async () => {
    try {
      const [g, r] = await Promise.all([api<Grant[]>("/grants/received"), api<AccessRequest[]>("/requests/outgoing")]);
      setGrants(g);
      setRequests(r);
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) setError(err instanceof ApiError ? err.message : "Couldn't load.");
    }
  }, []);

  useEffect(() => {
    if (user) load();
  }, [user, load]);

  // Live balance: refresh every 10 s while the tab is visible.
  const refresh = useCallback(async () => {
    try {
      setGrants(await api<Grant[]>("/grants/received"));
    } catch {}
  }, []);
  usePoll(refresh, 10_000, !!user);

  async function sendRequest(e: React.FormEvent) {
    e.preventDefault();
    setSending(true);
    setSendMsg(null);
    try {
      const r = await api<AccessRequest>("/requests", {
        method: "POST",
        body: { owner_handle: handle.trim().replace(/^@/, ""), note },
      });
      setRequests((list) => [r, ...list]);
      setSendMsg({ ok: true, text: `Request sent to ${r.owner.name}.` });
      setHandle("");
      setNote("");
    } catch (err) {
      setSendMsg({ ok: false, text: err instanceof ApiError ? err.message : "Couldn't send the request." });
    } finally {
      setSending(false);
    }
  }

  async function cancel(id: string) {
    try {
      const r = await api<AccessRequest>(`/requests/${id}/cancel`, { method: "POST" });
      setRequests((list) => list.map((x) => (x.id === id ? r : x)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't cancel.");
    }
  }

  function clear() {
    setUser(null);
    setGrants(null);
    setRequests([]);
  }

  return (
    <>
      <AppHeader user={user} onSignOut={clear} />
      <main className="wrap page">
        <h1>My access</h1>
        <p className="mute">Budgets other people have lent you. Your prompts go through ShareBox to the provider; the owner only sees costs.</p>
        <HowStrip who="guest" />
        {(meError || error) && <p className="error" role="alert">{meError || error}</p>}

        <section aria-labelledby="mine-h">
          <h2 id="mine-h">Grants</h2>
          {grants === null && !error && <p className="mute">Loading…</p>}
          {grants?.length === 0 && <p className="mute">No one has lent you budget yet. Ask with the form below, or open an invite link.</p>}
          <ul className="list">
            {grants?.map((g) => <GuestGrant key={g.id} g={g} now={now} onKeyIssued={(prefix) =>
              setGrants((list) => (list ?? []).map((x) => (x.id === g.id ? { ...x, guest_key_prefix: prefix } : x)))} />)}
          </ul>
        </section>

        <section aria-labelledby="ask-h" className="grid">
          <div>
            <h2 id="ask-h">Ask for access</h2>
            <form onSubmit={sendRequest} className="panel">
              <label htmlFor="a-handle">Owner&apos;s handle</label>
              <input id="a-handle" value={handle} onChange={(e) => setHandle(e.target.value)} required placeholder="e.g. aman-3f9c2a" spellCheck={false} />
              <p className="hint">It&apos;s the last part of their request link.</p>
              <label htmlFor="a-note">Note (optional)</label>
              <input id="a-note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} placeholder="What you'll use it for" />
              {sendMsg && <p className={sendMsg.ok ? "ok" : "error"} role="status">{sendMsg.text}</p>}
              <button type="submit" disabled={sending} style={{ marginTop: 16 }}>{sending ? "Sending…" : "Send request"}</button>
            </form>
          </div>
          <div>
            <h2>Your requests</h2>
            {requests.length === 0 && <p className="mute">None yet.</p>}
            <ul className="list">
              {requests.map((r) => (
                <li key={r.id} className="item itemhead">
                  <div>
                    <b>{r.owner.name}</b> <span className="mute">· {when(r.created_at)}</span>
                    <div className={`small req-${r.status}`}>{r.status === "pending" ? "Waiting for approval" : r.status[0].toUpperCase() + r.status.slice(1)}</div>
                  </div>
                  {r.status === "pending" && <button className="ghost" onClick={() => cancel(r.id)}>Cancel</button>}
                </li>
              ))}
            </ul>
          </div>
        </section>
      </main>
    </>
  );
}

function GuestGrant({ g, now, onKeyIssued }: { g: Grant; now: number; onKeyIssued: (prefix: string) => void }) {
  const [key, setKey] = useState<GuestKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmReplace, setConfirmReplace] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [panel, setPanel] = useState<"none" | "setup" | "usage">("none");
  const usable = g.status === "active" || g.status === "paused";

  // "Shown once": drop the key from memory when this page is hidden or left
  // (Cache Components keeps hidden pages mounted; their effects are cleaned up).
  useEffect(() => () => setKey(null), []);

  async function issue() {
    setBusy(true);
    setError(null);
    try {
      const k = await api<GuestKey>(`/grants/${g.id}/key`, { method: "POST" });
      setKey(k);
      onKeyIssued(k.prefix);
      setConfirmReplace(false);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't issue a key.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="item">
      <div className="itemhead">
        <div><b>From {g.owner.name}</b>{g.label && <span className="mute"> · {g.label}</span>}</div>
        {g.guest_key_prefix && !key && <span className="mute small mono">Key {g.guest_key_prefix}…</span>}
      </div>
      <GrantSummary g={g} now={now} />
      <GrantWarning g={g} now={now} role="guest" />

      {key && (
        <div className="reveal">
          <p><b>Your ShareBox key.</b> Copy it now: it won&apos;t be shown again.</p>
          <CopyField label="Guest key" value={key.key} />
          <p className="small">Set up your tool below; the key is already filled in.</p>
          <SetupGuide apiKey={key.key} providers={g.providers} />
          <button className="ghost" onClick={() => setKey(null)}>I&apos;ve saved it</button>
        </div>
      )}

      {!key && g.status !== "pending" && (
        <div className="row toggles">
          {g.status === "active" && <Link href={`/chat/${g.id}`} className="btn sm solid">Open web chat</Link>}
          {usable && (
            <button className="link" aria-expanded={panel === "setup"} onClick={() => setPanel(panel === "setup" ? "none" : "setup")}>
              {panel === "setup" ? "Hide setup" : "How to connect your tool"}
            </button>
          )}
          <button className="link" aria-expanded={panel === "usage"} onClick={() => setPanel(panel === "usage" ? "none" : "usage")}>
            {panel === "usage" ? "Hide usage" : "Show my usage"}
          </button>
        </div>
      )}
      {!key && panel === "setup" && <SetupGuide apiKey={null} providers={g.providers} />}
      {!key && panel === "usage" && <UsagePanel grantId={g.id} live={g.status === "active"} />}

      {usable && !key && (
        <div className="controls">
          {!g.guest_key_prefix && <button disabled={busy} onClick={issue}>{busy ? "Creating…" : "Get my key"}</button>}
          {g.guest_key_prefix && !confirmReplace && (
            <button className="ghost" onClick={() => setConfirmReplace(true)}>Lost it? Get a new key…</button>
          )}
          {g.guest_key_prefix && confirmReplace && (
            <div className="inline">
              <span className="small">The old key stops working.</span>
              <button disabled={busy} onClick={issue}>Replace key</button>
              <button className="ghost" onClick={() => setConfirmReplace(false)}>Cancel</button>
            </div>
          )}
        </div>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </li>
  );
}
