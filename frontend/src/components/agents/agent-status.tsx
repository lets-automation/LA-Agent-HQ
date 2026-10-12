import { Loader2, Pause, XCircle } from "lucide-react";
import type { Agent } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Status pill with icon + label (never color alone). */
export function AgentStatusBadge({ agent, className }: { agent: Pick<Agent, "status" | "working">; className?: string }) {
  const base = "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium";
  if (agent.status === "paused")
    return (
      <span className={cn(base, "text-muted-foreground", className)}>
        <Pause className="size-3" /> Paused
      </span>
    );
  if (agent.status === "terminated")
    return (
      <span className={cn(base, "text-muted-foreground", className)}>
        <XCircle className="size-3" /> Retired
      </span>
    );
  if (agent.working)
    return (
      <span className={cn(base, className)}>
        <Loader2 className="size-3 animate-spin" style={{ color: "var(--chart-series)" }} /> Working
      </span>
    );
  return (
    <span className={cn(base, className)}>
      <span className="size-2 rounded-full" style={{ background: "var(--status-good)" }} /> Idle
    </span>
  );
}
