import { AlertOctagon, CheckCircle2, Circle, CircleDashed, CircleDot, Eye, Flag } from "lucide-react";
import { statusLabel } from "@/lib/tasks";
import type { TaskPriority, TaskStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

const ICON = { backlog: CircleDashed, todo: Circle, in_progress: CircleDot, review: Eye, done: CheckCircle2, blocked: AlertOctagon };

const ICON_COLOR: Partial<Record<TaskStatus, string>> = {
  done: "var(--status-good)",
  blocked: "var(--status-critical)",
  in_progress: "var(--chart-series)",
};

/** Status with icon + label (never colour alone). */
export function StatusPill({ status, className }: { status: TaskStatus; className?: string }) {
  const Icon = ICON[status];
  return (
    <span className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs", className)}>
      <Icon className="size-3" style={{ color: ICON_COLOR[status] }} />
      {statusLabel(status)}
    </span>
  );
}

export function PriorityTag({ priority }: { priority: TaskPriority }) {
  if (priority === "medium" || priority === "low") return <span className="text-xs text-muted-foreground capitalize">{priority}</span>;
  return (
    <span className="inline-flex items-center gap-1 text-xs font-medium capitalize">
      <Flag className="size-3" style={{ color: priority === "urgent" ? "var(--status-critical)" : "var(--status-warning)" }} />
      {priority}
    </span>
  );
}
