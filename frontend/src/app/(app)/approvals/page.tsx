import type { Metadata } from "next";
import { ShieldCheck } from "lucide-react";
import { EmptyState } from "@/components/empty-state";

export const metadata: Metadata = { title: "Approvals" };

export default function Page() {
  return <EmptyState icon={ShieldCheck} title="Approvals" phase="Phase 2" description="Hire proposals and external actions (WhatsApp, email, social posts) wait here for your approve / edit / reject. Nothing external happens without you." />;
}
