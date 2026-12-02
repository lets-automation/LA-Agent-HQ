import { CircleAlert, Loader2, PauseCircle, XCircle, type LucideIcon } from "lucide-react";
import type { TodayState } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Colors that carry meaning (globals.css): working = blue, needs you = amber, done = green, failed = red. */
export type Tone = "working" | "needs" | "done" | "failed" | "idle";
export const TONE_COLOR: Record<Tone, string> = {
  working: "var(--status-working)",
  needs: "var(--status-warning)",
  done: "var(--status-good)",
  failed: "var(--status-critical)",
  idle: "var(--muted-foreground)",
};

/** A status pill: tinted background + colored icon + a word in the normal text color (readable in light and dark). */
export function StatusChip({
  tone,
  icon: Icon,
  spin,
  children,
  className,
}: {
  tone: Tone;
  icon: LucideIcon;
  spin?: boolean;
  children: React.ReactNode;
  className?: string;
}) {
  const color = TONE_COLOR[tone];
  return (
    <span
      className={cn("inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium", className)}
      style={{ background: `color-mix(in oklab, ${color} 15%, transparent)` }}
    >
      <Icon className={cn("size-3.5", spin && "animate-spin")} style={{ color }} aria-hidden />
      {children}
    </span>
  );
}

const STATE: Record<TodayState, { tone: Tone; icon: LucideIcon; label: string; spin?: boolean }> = {
  working: { tone: "working", icon: Loader2, label: "Working", spin: true },
  needs_you: { tone: "needs", icon: CircleAlert, label: "Needs you" },
  failed: { tone: "failed", icon: XCircle, label: "Failed" },
  paused: { tone: "idle", icon: PauseCircle, label: "Paused" },
  idle: { tone: "idle", icon: PauseCircle, label: "Idle" },
};

/** An agent's live state in plain words (Today team strip, Agents cards). */
export function AgentStateBadge({ state, className }: { state: TodayState; className?: string }) {
  const s = STATE[state];
  if (state === "idle")
    return (
      <span className={cn("inline-flex shrink-0 items-center gap-1.5 rounded-full bg-muted px-2.5 py-0.5 text-xs font-medium", className)}>
        <span className="size-2 rounded-full" style={{ background: "var(--status-good)" }} aria-hidden /> Idle
      </span>
    );
  return (
    <StatusChip tone={s.tone} icon={s.icon} spin={s.spin} className={className}>
      {s.label}
    </StatusChip>
  );
}
