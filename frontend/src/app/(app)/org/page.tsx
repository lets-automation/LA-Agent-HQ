import type { Metadata } from "next";
import { Network } from "lucide-react";
import { EmptyState } from "@/components/empty-state";

export const metadata: Metadata = { title: "Org chart" };

export default function Page() {
  return <EmptyState icon={Network} title="Org chart" phase="Phase 2" description="A live tree of who reports to whom: Board (you) → Chief → managers → specialists. Drag an agent to change its manager." />;
}
