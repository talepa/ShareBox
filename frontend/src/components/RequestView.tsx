"use client";

import { useRouter } from "next/navigation";
import AuthShell from "@/components/AuthShell";
import { useEffect, useState } from "react";
import { api, ApiError, type Person } from "@/lib/api";
import { useMe } from "@/lib/useMe";

export default function RequestView({ handle }: { handle: string }) {
  const router = useRouter();
  const { user } = useMe();
  const [owner, setOwner] = useState<Person | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!user) return;
    api<Person>(`/users/${encodeURIComponent(handle)}`)
      .then(setOwner)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Couldn't load."));
  }, [user, handle]);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/requests", { method: "POST", body: { owner_handle: handle, note } });
      router.push("/access");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't send the request.");
    } finally {
      setBusy(false);
    }
  }

  const isSelf = owner && user && owner.id === user.id;

  return (
    <AuthShell
      title="Someone can lend you AI budget"
      text="Send a request. If they approve, you get your own ShareBox key to paste into Claude Code, Cursor, Codex or any OpenAI-compatible tool."
    >
      {!owner && !error && <p className="mute">Loading…</p>}
      {error && !owner && <p className="error" role="alert">{error}</p>}
      {owner && (
        <>
          <h1>Ask {owner.name} for AI budget</h1>
          {isSelf ? (
            <p className="mute">This is your own request link. Send it to someone who wants to use your budget.</p>
          ) : (
            <form onSubmit={send}>
              <p className="mute">They&apos;ll choose how much, for how long, and which models. You&apos;ll get a key once they approve.</p>
              <label htmlFor="r-note">Note (optional)</label>
              <input id="r-note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} placeholder="What you'll use it for" />
              {error && <p className="error" role="alert">{error}</p>}
              <button type="submit" disabled={busy}>{busy ? "Sending…" : "Send request"}</button>
            </form>
          )}
        </>
      )}
    </AuthShell>
  );
}
