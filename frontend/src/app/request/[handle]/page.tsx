import type { Metadata } from "next";
import { Suspense } from "react";
import RequestView from "@/components/RequestView";

export const metadata: Metadata = { title: "Request access · ShareBox" };

// `params` is a runtime value under Cache Components, so it's read inside <Suspense>.
async function WithHandle({ params }: { params: Promise<{ handle: string }> }) {
  const { handle } = await params;
  return <RequestView handle={handle} />;
}

export default function RequestPage({ params }: { params: Promise<{ handle: string }> }) {
  return (
    <Suspense fallback={<main className="auth"><p className="mute">Loading…</p></main>}>
      <WithHandle params={params} />
    </Suspense>
  );
}
