"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Provider, type ProviderKey, type User } from "@/lib/api";

const PROVIDERS: { id: Provider; name: string; hint: string }[] = [
  { id: "anthropic", name: "Anthropic", hint: "Starts with sk-ant-api. Create one at console.anthropic.com." },
  { id: "openai", name: "OpenAI", hint: "Starts with sk-. Create one at platform.openai.com." },
  { id: "google", name: "Google", hint: "Starts with AIza. Create one in Google AI Studio." },
];
const providerName = (p: Provider) => PROVIDERS.find((x) => x.id === p)?.name ?? p;

export default function KeysView() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [keys, setKeys] = useState<ProviderKey[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [provider, setProvider] = useState<Provider>("anthropic");
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const me = await api<User>("/auth/me");
      setUser(me);
      setKeys(await api<ProviderKey[]>("/keys"));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) router.replace("/login");
      else setLoadError(err instanceof ApiError ? err.message : "Couldn't load your keys.");
    }
  }, [router]);

  useEffect(() => {
    load();
  }, [load]);

  async function addKey(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const formEl = e.currentTarget;
    const form = new FormData(formEl);
    setAdding(true);
    setAddError(null);
    try {
      const created = await api<ProviderKey>("/keys", {
        method: "POST",
        body: { provider, label: form.get("label"), api_key: form.get("api_key") },
      });
      setKeys((k) => [created, ...(k ?? [])]);
      formEl.reset();
    } catch (err) {
      setAddError(err instanceof ApiError ? err.message : "Couldn't add the key.");
      // Clear the key field either way, so the secret doesn't sit in the page.
      (formEl.elements.namedItem("api_key") as HTMLInputElement).value = "";
    } finally {
      setAdding(false);
    }
  }

  async function removeKey(id: string) {
    setDeletingId(id);
    try {
      await api<void>(`/keys/${id}`, { method: "DELETE" });
      setKeys((k) => (k ?? []).filter((x) => x.id !== id));
      setConfirmId(null);
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.message : "Couldn't delete the key.");
    } finally {
      setDeletingId(null);
    }
  }

  async function signOut() {
    await api<void>("/auth/logout", { method: "POST" }).catch(() => undefined);
    // This page stays mounted (hidden) after navigation; don't keep the last user's data in it.
    setUser(null);
    setKeys(null);
    setConfirmId(null);
    router.replace("/login");
  }

  const hint = PROVIDERS.find((p) => p.id === provider)!.hint;

  return (
    <>
      <header className="bar">
        <div className="wrap">
          <Link href="/keys" className="brand"><span>Share</span>Box</Link>
          <nav>
            {user && <span className="mute">{user.name}</span>}
            <button className="link" onClick={signOut}>Sign out</button>
          </nav>
        </div>
      </header>

      <main className="wrap page">
        <div className="grid">
          <section aria-labelledby="keys-h">
            <h1 id="keys-h">Provider keys</h1>
            <p className="mute">
              These are the keys your guests&apos; requests will run on. Once saved, a key is
              encrypted and never shown again — only its last four characters.
            </p>
            {loadError && <p className="error" role="alert">{loadError}</p>}
            {keys === null && !loadError && <p className="mute">Loading…</p>}
            {keys !== null && keys.length === 0 && (
              <div className="empty">
                <h2>No keys yet</h2>
                <p className="mute" style={{ margin: 0 }}>
                  Add an API key from Anthropic, OpenAI or Google to start lending budget.
                </p>
              </div>
            )}
            {keys !== null && keys.length > 0 && (
              <ul className="keys">
                {keys.map((k) => (
                  <li key={k.id}>
                    <div>
                      <div className="label">{k.label}</div>
                      <div className="meta">
                        {providerName(k.provider)} · <span className="masked">••••{k.last4}</span> · added{" "}
                        {new Date(k.created_at).toLocaleDateString()}
                      </div>
                    </div>
                    <div className="actions">
                      {confirmId === k.id ? (
                        <>
                          <span className="meta">Delete this key?</span>
                          <button className="danger" disabled={deletingId === k.id} onClick={() => removeKey(k.id)}>
                            {deletingId === k.id ? "Deleting…" : "Delete"}
                          </button>
                          <button className="ghost" onClick={() => setConfirmId(null)}>Cancel</button>
                        </>
                      ) : (
                        <button className="ghost" onClick={() => setConfirmId(k.id)}>Delete</button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="add" aria-labelledby="add-h">
            <h2 id="add-h">Add a key</h2>
            <form onSubmit={addKey}>
              <label htmlFor="provider">Provider</label>
              <select id="provider" value={provider} onChange={(e) => setProvider(e.target.value as Provider)}>
                {PROVIDERS.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>

              <label htmlFor="label">Label</label>
              <input id="label" name="label" required maxLength={80} placeholder="e.g. Personal key" />

              <label htmlFor="api_key">API key</label>
              <input
                id="api_key"
                name="api_key"
                type="password"
                required
                autoComplete="off"
                spellCheck={false}
              />
              <p className="hint">{hint}</p>

              <div className="notice">
                <b>API keys only</b>
                Don&apos;t paste a Claude Pro/Max, ChatGPT Plus or Cursor login or token. Sharing
                subscriptions breaks provider terms, and ShareBox will refuse them.
              </div>

              {addError && <p className="error" role="alert">{addError}</p>}
              <button type="submit" disabled={adding}>
                {adding ? "Checking with provider…" : "Validate and save"}
              </button>
            </form>
          </section>
        </div>
      </main>
    </>
  );
}
