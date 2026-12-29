"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Alert } from "@/lib/api";
import { when } from "@/lib/format";
import { usePoll } from "@/lib/usePoll";

/** Header alerts: budget at 80% / used up, time at 80% / up, revoked. Checked every 30 s. */
export default function Alerts() {
  const [items, setItems] = useState<Alert[]>([]);
  const [unread, setUnread] = useState(0);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      const r = await api<{ unread: number; items: Alert[] }>("/notifications");
      setItems(r.items);
      setUnread(r.unread);
    } catch {}
  }, []);

  useEffect(() => {
    load();
  }, [load]);
  usePoll(load, 30_000);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  async function toggle() {
    const next = !open;
    setOpen(next);
    if (next && unread > 0) {
      setUnread(0);
      await api("/notifications/read", { method: "POST" }).catch(() => undefined);
    }
  }

  return (
    <div className="alerts" ref={box}>
      <button className="link alerts-btn" aria-expanded={open} aria-haspopup="true" onClick={toggle}>
        Alerts{unread > 0 && <span className="count" aria-label={`${unread} unread`}>{unread}</span>}
      </button>
      {open && (
        <div className="alerts-panel" role="dialog" aria-label="Alerts">
          {items.length === 0 && <p className="mute small">Nothing yet. You&apos;ll see budget and time alerts here.</p>}
          <ul>
            {items.map((a) => (
              <li key={a.id} className={a.read ? "" : "new"}>
                <Link href={a.role === "owner" ? "/sharing" : "/access"} onClick={() => setOpen(false)}>
                  <b>{a.title}</b>
                  <span>{a.text}</span>
                  <span className="mute small">{when(a.created_at)}</span>
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
