import type { Metadata } from "next";
import { Suspense } from "react";
import ChatView from "@/components/ChatView";

export const metadata: Metadata = { title: "Chat · ShareBox" };

// `params` is a runtime value under Cache Components, so it's read inside <Suspense>.
async function WithGrant({ params }: { params: Promise<{ grantId: string }> }) {
  const { grantId } = await params;
  return <ChatView grantId={grantId} />;
}

export default function ChatPage({ params }: { params: Promise<{ grantId: string }> }) {
  return (
    <Suspense fallback={<main className="wrap page"><p className="mute">Loading…</p></main>}>
      <WithGrant params={params} />
    </Suspense>
  );
}
