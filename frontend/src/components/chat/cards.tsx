"use client";

import Link from "next/link";
import useSWR from "swr";
import { Download, FileText, HelpCircle, ListTodo } from "lucide-react";
import { HireCard } from "@/components/agents/hire-review";
import { ApprovalCard } from "@/components/approvals/approval-review";
import { StatusPill } from "@/components/tasks/pills";
import { Skeleton } from "@/components/ui/skeleton";
import { MissionCard } from "./mission-card";
import { ResearchCard } from "./research-card";
import type { Card, TaskRow } from "@/lib/types";

/** Inline cards an agent produces in chat. Each kind registers its renderer here. */
export function ChatCards({ cards }: { cards: Card[] }) {
  if (cards.length === 0) return null;
  return (
    <div className="mt-3 flex flex-col gap-2">
      {cards.map((card, i) => (
        <ChatCard key={`${card.kind}-${i}`} card={card} />
      ))}
    </div>
  );
}

function TaskCard({ taskId, title }: { taskId: number; title: string }) {
  const working = (t?: TaskRow) => t?.status === "todo" || t?.status === "in_progress";
  const { data: t, error: tError } = useSWR<TaskRow>(`/api/tasks/${taskId}`, { refreshInterval: (d) => (working(d) ? 4000 : 0) });
  return (
    <Link href={`/tasks/${taskId}`} className="flex items-center gap-3 rounded-2xl border bg-card p-3 text-sm transition-colors hover:bg-muted/40">
      <ListTodo className="size-4 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1">
        <span className="block text-xs text-muted-foreground">Task created{t?.assignee_name ? ` · ${t.assignee_avatar} ${t.assignee_name}` : ""}</span>
        <span className="block truncate font-medium">{t?.title ?? title}</span>
      </span>
      {t ? <StatusPill status={t.status} /> : tError ? <span className="text-xs text-muted-foreground">no longer available</span> : <Skeleton className="h-5 w-20 rounded-full" />}
    </Link>
  );
}

function DeliverableCard({ id, title, format = "docx" }: { id: number; title: string; format?: string }) {
  return (
    <div className="flex items-center gap-3 rounded-2xl border bg-card p-3 text-sm" style={{ borderColor: "color-mix(in oklab, var(--status-good) 40%, transparent)" }}>
      <FileText className="size-4 shrink-0" style={{ color: "var(--status-good)" }} />
      <span className="min-w-0 flex-1">
        <span className="block text-xs text-muted-foreground">Deliverable ready</span>
        <Link href={`/deliverables/${id}`} className="block truncate font-medium hover:underline">
          {title}
        </Link>
      </span>
      <a href={`/api/deliverables/${id}/download?format=${format}`} className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground" aria-label={`Download ${title}`}>
        <Download className="size-4" />
      </a>
    </div>
  );
}

function ChatCard({ card }: { card: Card }) {
  switch (card.kind) {
    case "hire":
      return <HireCard hireId={Number(card.hire_id)} />;
    case "approval":
      return <ApprovalCard approvalId={Number(card.approval_id)} />;
    case "mission":
      return <MissionCard missionId={Number(card.mission_id)} />;
    case "research":
      return <ResearchCard jobId={Number(card.job_id)} />;
    case "task":
      return <TaskCard taskId={Number(card.task_id)} title={String(card.title ?? "")} />;
    case "deliverable":
      return <DeliverableCard id={Number(card.deliverable_id)} title={String(card.title ?? "Deliverable")} format={card.format ? String(card.format) : undefined} />;
    case "question":
      return (
        <div className="flex items-start gap-3 rounded-2xl border bg-card p-3 text-sm" style={{ borderColor: "color-mix(in oklab, var(--status-warning) 50%, transparent)" }}>
          <HelpCircle className="mt-0.5 size-4 shrink-0" />
          <span>
            <span className="block text-xs text-muted-foreground">{String(card.agent ?? "An agent")} needs a decision — reply in this chat</span>
            <span className="font-medium">{String(card.question ?? "")}</span>
          </span>
        </div>
      );
    default:
      return (
        <div className="rounded-xl border bg-card p-3 text-sm">
          <p className="font-medium">{String(card.title ?? card.kind)}</p>
        </div>
      );
  }
}
