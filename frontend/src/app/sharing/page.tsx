import type { Metadata } from "next";
import SharingView from "@/components/SharingView";

export const metadata: Metadata = { title: "Sharing · ShareBox" };

export default function SharingPage() {
  return <SharingView />;
}
