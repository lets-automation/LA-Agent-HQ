import type { Metadata } from "next";
import { KanbanSquare } from "lucide-react";
import { EmptyState } from "@/components/empty-state";

export const metadata: Metadata = { title: "Tasks" };

export default function Page() {
  return <EmptyState icon={KanbanSquare} title="Tasks" phase="Phase 3" description="A Kanban board of everything the agents are working on, with each task's goal chain, comments, deliverables and cost." />;
}
