"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type User } from "./api";

export const RETURN_KEY = "sb_return";

/** Loads the signed-in user. If signed out, remembers this page and goes to /login. */
export function useMe() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setUser(await api<User>("/auth/me"));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        try {
          sessionStorage.setItem(RETURN_KEY, window.location.pathname);
        } catch {}
        router.replace("/login");
      } else {
        setError(err instanceof ApiError ? err.message : "Couldn't load your account.");
      }
    }
  }, [router]);

  useEffect(() => {
    load();
  }, [load]);

  return { user, setUser, error };
}

/** A clock that ticks every 30 s, for "time left" labels. 0 until mounted (no clock reads while prerendering). */
export function useNow(intervalMs = 30_000): number {
  const [now, setNow] = useState(0);
  useEffect(() => {
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}
