import type { Metadata } from "next";
import { Suspense } from "react";
import InviteView from "@/components/InviteView";

export const metadata: Metadata = { title: "Invite · ShareBox", referrer: "no-referrer" };

async function WithToken({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <InviteView token={token} />;
}

export default function InvitePage({ params }: { params: Promise<{ token: string }> }) {
  return (
    <Suspense fallback={<main className="auth"><p className="mute">Loading…</p></main>}>
      <WithToken params={params} />
    </Suspense>
  );
}
