import type { Metadata } from "next";
import AccessView from "@/components/AccessView";

export const metadata: Metadata = { title: "My access · ShareBox" };

export default function AccessPage() {
  return <AccessView />;
}
