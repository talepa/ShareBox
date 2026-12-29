import type { Metadata } from "next";
import KeysView from "@/components/KeysView";

export const metadata: Metadata = { title: "Provider keys · ShareBox" };

export default function KeysPage() {
  return <KeysView />;
}
