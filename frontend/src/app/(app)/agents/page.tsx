import type { Metadata } from "next";
import { Bot } from "lucide-react";
import { EmptyState } from "@/components/empty-state";

export const metadata: Metadata = { title: "Agents" };

export default function Page() {
  return <EmptyState icon={Bot} title="Agents" phase="Phase 2" description="Your AI team will appear here: the Chief, Research Analyst, Lead Hunter, Sales Writer, Content Marketer, Tech Lead and Ops Reporter, each with model, status, budget and schedule." />;
}
