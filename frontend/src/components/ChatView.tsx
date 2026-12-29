"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import AppHeader from "@/components/AppHeader";
import GrantSummary from "@/components/GrantSummary";
import { api, ApiError, type Grant } from "@/lib/api";
import { useMe, useNow } from "@/lib/useMe";
import { usePoll } from "@/lib/usePoll";

type Msg = { role: "user" | "assistant"; content: string; model?: string; error?: boolean; stopped?: boolean };

/**
 * Web chat for a guest. It uses a short-lived ShareBox key kept only in this component's memory,
 * and talks to the same gateway as any tool (through /gw on this origin), so the same budget,
 * limits and usage records apply. The conversation lives only in this page; nothing is stored.
 */
export default function ChatView({ grantId }: { grantId: string }) {
  const { user, setUser, error: meError } = useMe();
  const now = useNow();
  const [grant, setGrant] = useState<Grant | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [model, setModel] = useState("");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const keyRef = useRef<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  const loadGrant = useCallback(async () => {
    try {
      setGrant(await api<Grant>(`/grants/${grantId}`));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't load this grant.");
    }
  }, [grantId]);

  const newKey = useCallback(async (): Promise<string> => {
    const r = await api<{ key: string }>(`/grants/${grantId}/web-key`, { method: "POST" });
    keyRef.current = r.key;
    return r.key;
  }, [grantId]);

  // Keeps the balance, status and time left current (a stopped reply is charged a little later).
  usePoll(loadGrant, 5_000, !!user);

  // Start: grant, a web key, and the models this grant allows.
  useEffect(() => {
    if (!user) return;
    let cancelled = false;
    (async () => {
      await loadGrant();
      try {
        const key = await newKey();
        const r = await fetch("/gw/v1/models", { headers: { Authorization: `Bearer ${key}` } });
        const body = await r.json();
        if (!r.ok) throw new Error(body?.error?.message ?? "Couldn't load models.");
        const ids: string[] = body.data.map((m: { id: string }) => m.id);
        if (!cancelled) {
          setModels(ids);
          setModel((m) => m || ids.filter((i) => /sonnet/.test(i)).pop() || ids.filter((i) => /-sol$|-flash$/.test(i)).pop() || ids[0] || "");
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof ApiError || err instanceof Error ? err.message : "Chat isn't available.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [user, loadGrant, newKey]);

  // Forget the key and the conversation when this page is hidden or left.
  useEffect(
    () => () => {
      abortRef.current?.abort();
      keyRef.current = null;
      setMsgs([]);
    },
    [],
  );

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [msgs]);

  async function post(history: Msg[], signal: AbortSignal, retried = false): Promise<Response> {
    const key = keyRef.current ?? (await newKey());
    const r = await fetch("/gw/v1/chat/completions", {
      method: "POST",
      signal,
      headers: { "content-type": "application/json", Authorization: `Bearer ${key}` },
      body: JSON.stringify({
        model,
        stream: true,
        messages: history.filter((m) => !m.error).map(({ role, content }) => ({ role, content })),
      }),
    });
    if (r.status === 401 && !retried) {
      await newKey(); // the web key lapsed: get a fresh one and try once more
      return post(history, signal, true);
    }
    return r;
  }

  async function send(e?: React.FormEvent) {
    e?.preventDefault();
    const text = input.trim();
    if (!text || busy || !model) return;
    const history: Msg[] = [...msgs, { role: "user", content: text }];
    setMsgs([...history, { role: "assistant", content: "", model }]);
    setInput("");
    setBusy(true);
    setError(null);
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    const update = (fn: (m: Msg) => Msg) =>
      setMsgs((list) => list.map((m, i) => (i === list.length - 1 ? fn(m) : m)));

    try {
      const r = await post(history, ctrl.signal);
      if (!r.ok || !r.body) {
        const body = await r.json().catch(() => null);
        update((m) => ({ ...m, content: body?.error?.message ?? `Request failed (${r.status}).`, error: true }));
        return;
      }
      const reader = r.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let cut: number;
        while ((cut = buf.indexOf("\n\n")) >= 0) {
          const event = buf.slice(0, cut);
          buf = buf.slice(cut + 2);
          for (const line of event.split("\n")) {
            if (!line.startsWith("data:")) continue;
            const data = line.slice(5).trim();
            if (data === "[DONE]") continue;
            try {
              const delta = JSON.parse(data)?.choices?.[0]?.delta?.content;
              if (typeof delta === "string" && delta) update((m) => ({ ...m, content: m.content + delta }));
            } catch {}
          }
        }
      }
    } catch (err) {
      if ((err as Error).name === "AbortError") update((m) => ({ ...m, stopped: true }));
      else update((m) => ({ ...m, content: m.content || "Couldn't reach ShareBox.", error: !m.content }));
    } finally {
      setBusy(false);
      abortRef.current = null;
      loadGrant(); // fresh balance
    }
  }

  function onKey(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  }

  const active = grant?.status === "active";

  return (
    <>
      <AppHeader user={user} onSignOut={() => { keyRef.current = null; setUser(null); setMsgs([]); }} />
      <main className="wrap page chatpage">
        <p className="small"><Link href="/access">← My access</Link></p>
        <div className="chat-head">
          <div>
            <h1>Chat</h1>
            {grant && <p className="mute">On {grant.owner.name}&apos;s budget{grant.label ? ` · ${grant.label}` : ""}. This conversation isn&apos;t saved anywhere; it&apos;s gone when you leave the page.</p>}
          </div>
          {models.length > 0 && (
            <div className="chat-model">
              <label htmlFor="c-model">Model</label>
              <select id="c-model" value={model} onChange={(e) => setModel(e.target.value)} disabled={busy}>
                {models.map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
            </div>
          )}
        </div>
        {grant && <GrantSummary g={grant} now={now} />}
        {(meError || error) && <p className="error" role="alert">{meError || error}</p>}

        <div className="chat-log" aria-live="polite">
          {msgs.length === 0 && active && <p className="mute chat-empty">Ask anything. Each reply is charged to the budget above at the model&apos;s price.</p>}
          {msgs.map((m, i) => (
            <div key={i} className={`msg ${m.role}${m.error ? " err" : ""}`}>
              <div className="msg-who">{m.role === "user" ? "You" : m.model}</div>
              <div className="msg-body"><Rich text={m.content || (busy && i === msgs.length - 1 ? "…" : "")} /></div>
              {m.stopped && <div className="mute small">Stopped. The model may still finish this reply in the background, and the full reply is charged.</div>}
            </div>
          ))}
          <div ref={endRef} className="chat-end" />
        </div>

        <form className="chat-input" onSubmit={send}>
          <label htmlFor="c-input" className="sr-only">Message</label>
          <textarea id="c-input" rows={3} value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={onKey}
            placeholder={active ? "Message (Enter to send, Shift+Enter for a new line)" : "Chat is available while the grant is active."}
            disabled={!active || !model} />
          <div className="row">
            {busy ? (
              <button type="button" className="ghost" onClick={() => abortRef.current?.abort()}>Stop</button>
            ) : (
              <button type="submit" disabled={!active || !model || !input.trim()}>Send</button>
            )}
            {msgs.length > 0 && !busy && <button type="button" className="link" onClick={() => setMsgs([])}>New chat</button>}
          </div>
        </form>
      </main>
    </>
  );
}

/** Plain text with ``` fenced code shown as code blocks. No HTML is ever injected. */
function Rich({ text }: { text: string }) {
  const parts = text.split(/```/);
  return (
    <>
      {parts.map((p, i) =>
        i % 2 === 1 ? (
          <pre key={i} className="msg-code"><code>{p.replace(/^[\w+-]*\n/, "")}</code></pre>
        ) : (
          <span key={i} className="msg-text">{p}</span>
        ),
      )}
    </>
  );
}
