import type { Metadata } from "next";
import { BookOpen } from "lucide-react";
import { EmptyState } from "@/components/empty-state";

export const metadata: Metadata = { title: "Knowledge" };

export default function Page() {
  return <EmptyState icon={BookOpen} title="Knowledge" phase="Phase 5" description="Upload services, pricing, case studies, proposals and SOPs. Agents search them and cite them in their work." />;
}
