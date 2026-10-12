import type { Metadata } from "next";
import { Activity } from "lucide-react";
import { EmptyState } from "@/components/empty-state";

export const metadata: Metadata = { title: "Activity" };

export default function Page() {
  return <EmptyState icon={Activity} title="Activity" phase="Phase 4" description="A live feed of every agent run and event, so you can watch your company work in real time." />;
}
