import type { Metadata } from "next";
import { Wallet } from "lucide-react";
import { EmptyState } from "@/components/empty-state";

export const metadata: Metadata = { title: "Budget" };

export default function Page() {
  return <EmptyState icon={Wallet} title="Budget" phase="Phase 1" description="This month's AI spend against your budget, per agent, task and model, with a daily chart." />;
}
