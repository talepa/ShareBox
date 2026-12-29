"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import Alerts from "@/components/Alerts";
import Brand from "@/components/Brand";
import { api, type User } from "@/lib/api";

const NAV = [
  { href: "/keys", label: "Keys" },
  { href: "/sharing", label: "Sharing" },
  { href: "/access", label: "My access" },
];

export default function AppHeader({ user, onSignOut }: { user: User | null; onSignOut?: () => void }) {
  const router = useRouter();
  const path = usePathname();

  async function signOut() {
    await api<void>("/auth/logout", { method: "POST" }).catch(() => undefined);
    onSignOut?.();
    router.replace("/login");
  }

  return (
    <header className="bar">
      <div className="wrap">
        <Brand href="/keys" />
        <nav aria-label="Main">
          {NAV.map((n) => (
            <Link key={n.href} href={n.href} aria-current={path === n.href ? "page" : undefined} className="navlink">
              {n.label}
            </Link>
          ))}
          {user && <Alerts />}
          {user && <span className="mute">{user.name}</span>}
          <button className="link" onClick={signOut}>Sign out</button>
        </nav>
      </div>
    </header>
  );
}
