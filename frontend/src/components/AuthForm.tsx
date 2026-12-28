"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import AuthShell from "@/components/AuthShell";
import { api, ApiError, type User } from "@/lib/api";
import { safeReturnPath } from "@/lib/format";
import { RETURN_KEY } from "@/lib/useMe";

export default function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const isSignup = mode === "signup";

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const formEl = e.currentTarget;
    const form = new FormData(formEl);
    setBusy(true);
    setError(null);
    try {
      await api<User>(isSignup ? "/auth/signup" : "/auth/login", {
        method: "POST",
        body: {
          email: form.get("email"),
          password: form.get("password"),
          ...(isSignup ? { name: form.get("name") } : {}),
        },
      });
      // With cacheComponents, this page stays mounted (hidden) after navigating away,
      // so clear the password and reset the button before leaving.
      formEl.reset();
      let back: string | null = null;
      try {
        back = safeReturnPath(sessionStorage.getItem(RETURN_KEY));
        sessionStorage.removeItem(RETURN_KEY);
      } catch {}
      router.push(back ?? "/keys");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong.");
      (formEl.elements.namedItem("password") as HTMLInputElement).value = "";
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell
      title={isSignup ? "Lend AI credit without handing over your key" : "Welcome back"}
      text={
        isSignup
          ? "One account works both ways: share your own budget, or use budget someone lends you."
          : "Check what you've shared, approve requests, or grab the key for budget lent to you."
      }
    >
      <h1>{isSignup ? "Create your account" : "Sign in"}</h1>
      <form onSubmit={onSubmit} noValidate={false}>
        {isSignup && (
          <>
            <label htmlFor="name">Name</label>
            <input id="name" name="name" autoComplete="name" required maxLength={120} />
          </>
        )}
        <label htmlFor="email">Email</label>
        <input id="email" name="email" type="email" autoComplete="email" required />
        <label htmlFor="password">Password</label>
        <input
          id="password"
          name="password"
          type="password"
          autoComplete={isSignup ? "new-password" : "current-password"}
          required
          minLength={isSignup ? 10 : 1}
        />
        {isSignup && <p className="hint">At least 10 characters.</p>}
        {error && <p className="error" role="alert">{error}</p>}
        <button type="submit" disabled={busy}>
          {busy ? "Please wait…" : isSignup ? "Create account" : "Sign in"}
        </button>
      </form>
      <p className="switch mute">
        {isSignup ? (
          <>Already have an account? <Link href="/login">Sign in</Link></>
        ) : (
          <>New here? <Link href="/signup">Create an account</Link></>
        )}
      </p>
    </AuthShell>
  );
}
