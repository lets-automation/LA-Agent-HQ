"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { CalendarClock, CheckCircle2, CircleDashed, ClipboardList, FileText, Loader2, MessageSquare, OctagonX, PackageCheck, PauseCircle, type LucideIcon } from "lucide-react";
import { LoadError } from "@/components/load-error";
import { Markdown } from "@/components/chat/markdown";
import { EmptyState } from "@/components/empty-state";
import { selectClass } from "@/components/agents/agent-form";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ago, usd } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { AgentWork as Work, WorkItem, WorkState } from "@/lib/types";

const STATE: Record<WorkState, { label: string; icon: LucideIcon; colour: string }> = {
  waiting: { label: "Not started", icon: CircleDashed, colour: "var(--muted-foreground)" },
  working: { label: "In progress", icon: Loader2, colour: "var(--chart-series)" },
  delivered: { label: "Delivered, waiting for review", icon: PackageCheck, colour: "var(--chart-series)" },
  done: { label: "Done", icon: CheckCircle2, colour: "var(--status-good)" },
  blocked: { label: "Blocked", icon: PauseCircle, colour: "var(--status-warning)" },
  failed: { label: "Failed", icon: OctagonX, colour: "var(--status-critical)" },
};
const SOURCE: Record<WorkItem["source"], { label: string; icon: LucideIcon }> = {
  task: { label: "Task", icon: ClipboardList },
  duty: { label: "Scheduled duty", icon: CalendarClock },
  chat: { label: "Your chat", icon: MessageSquare },
};
const FILTERS = {
  all: { label: "All", states: null },
  open: { label: "Open", states: ["waiting", "working"] },
  finished: { label: "Finished", states: ["delivered", "done"] },
  problems: { label: "Needs attention", states: ["blocked", "failed"] },
} as const;
type Filter = keyof typeof FILTERS;

function StateBadge({ state }: { state: WorkState }) {
  const s = STATE[state];
  return (
    <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium" style={{ color: s.colour }}>
      <s.icon className={`size-3.5 ${state === "working" ? "animate-spin" : ""}`} aria-hidden /> {s.label}
    </span>
  );
}

function Stat({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-xl font-semibold tabular-nums">{value}</dd>
      {hint && <dd className="text-xs text-muted-foreground">{hint}</dd>}
    </div>
  );
}

function openLink(i: WorkItem): { href: string; text: string } | null {
  if (i.source === "task") return { href: `/tasks/${i.ref_id}`, text: `Open task #${i.ref_id}` };
  if (i.source === "chat") return { href: `/c/${i.ref_id}`, text: i.chat_title ? `Open chat “${i.chat_title}”` : "Open the chat" };
  return null;
}

function Row({ item }: { item: WorkItem }) {
  const src = SOURCE[item.source];
  const link = openLink(item);
  return (
    <li>
      <details className="group">
        <summary className="flex cursor-pointer list-none items-start gap-3 p-3 hover:bg-muted/40 [&::-webkit-details-marker]:hidden">
          <src.icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-label={src.label} />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium">{item.title}</span>
            <span className="block text-xs text-muted-foreground">
              {src.label} · asked by {item.asked_by} · {ago(item.asked_at)}
              {item.mission ? ` · mission “${item.mission}”` : ""}
              {item.finished_at ? ` · finished ${ago(item.finished_at)}` : ""}
            </span>
          </span>
          <StateBadge state={item.state} />
        </summary>
        <div className="space-y-3 px-3 pb-4 pl-10 text-sm">
          <div>
            <p className="mb-1 text-xs font-medium text-muted-foreground">What was asked</p>
            <p className="rounded-lg bg-muted/50 p-2 whitespace-pre-wrap break-words">{item.request || item.title}</p>
          </div>
          <div>
            <p className="mb-1 text-xs font-medium text-muted-foreground">What it delivered</p>
            {item.output ? (
              <div className="max-h-72 overflow-y-auto rounded-lg border p-3">
                <Markdown>{item.output}</Markdown>
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">{item.state === "waiting" || item.state === "working" ? "Nothing yet: still working on it." : "No written result."}</p>
            )}
          </div>
          {item.deliverables.length > 0 && (
            <ul className="flex flex-wrap gap-2">
              {item.deliverables.map((d) => (
                <li key={d.id}>
                  <Link href={`/deliverables/${d.id}`} className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-muted/50">
                    <FileText className="size-3.5" /> {d.title}
                  </Link>
                </li>
              ))}
            </ul>
          )}
          {item.problem && <p className="rounded-lg border border-destructive/30 bg-destructive/5 p-2 text-xs text-destructive">{item.problem}</p>}
          <p className="flex flex-wrap gap-x-3 text-xs text-muted-foreground">
            {item.attempts > 1 && <span>{item.attempts} tries</span>}
            {item.cost_usd > 0 && <span>{usd(item.cost_usd)}</span>}
            {link && (
              <Link href={link.href} className="underline">
                {link.text}
              </Link>
            )}
          </p>
        </div>
      </details>
    </li>
  );
}

/** Work & progress: everything this agent was asked, what it delivered, and whether it is finished. */
export function AgentWork({ agentId, agentName }: { agentId: number; agentName: string }) {
  const { data, error: dataError, mutate: dataReload } = useSWR<Work>(`/api/agents/${agentId}/work`, { refreshInterval: 15_000 });
  const [filter, setFilter] = useState<Filter>("all");
  const [source, setSource] = useState<"" | WorkItem["source"]>("");
  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void dataReload()} />;
  if (!data) return <Skeleton className="h-48 w-full rounded-xl" />;
  const s = data.summary;
  if (s.total === 0)
    return <EmptyState icon={ClipboardList} title="No work yet" description={`When you or another agent give ${agentName} a task, chat with it or it runs a scheduled duty, it shows up here with the result.`} />;

  const allowed = FILTERS[filter].states as readonly WorkState[] | null;
  const items = data.items.filter((i) => (!allowed || allowed.includes(i.state)) && (!source || i.source === source));
  const segments: { state: WorkState; n: number }[] = (["done", "delivered", "working", "waiting", "blocked", "failed"] as WorkState[])
    .map((st) => ({ state: st, n: s.by_state[st] ?? 0 }))
    .filter((x) => x.n > 0);

  return (
    <div className="space-y-4">
      <section className="rounded-xl border p-4">
        <div className="flex items-baseline justify-between gap-2">
          <p className="text-sm font-medium">
            {s.finished} of {s.total} finished
          </p>
          <p className="text-sm text-muted-foreground tabular-nums">{s.completion_pct}%</p>
        </div>
        <div className="mt-2 flex h-2.5 gap-px overflow-hidden rounded-full bg-muted" role="img" aria-label={`${s.completion_pct}% of the work is finished`}>
          {segments.map((x) => (
            <span key={x.state} title={`${STATE[x.state].label}: ${x.n}`} style={{ width: `${(x.n / s.total) * 100}%`, background: STATE[x.state].colour }} />
          ))}
        </div>
        <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
          {segments.map((x) => (
            <span key={x.state} className="inline-flex items-center gap-1">
              <span className="size-2 rounded-sm" style={{ background: STATE[x.state].colour }} /> {STATE[x.state].label} {x.n}
            </span>
          ))}
        </div>
        <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat label="Open" value={s.open} />
          <Stat label="Needs attention" value={s.problems} />
          <Stat label="Finished this week" value={s.finished_this_week} />
          <Stat label="Avg. time per task" value={s.avg_task_hours === null ? "–" : s.avg_task_hours < 1 ? `${Math.max(1, Math.round(s.avg_task_hours * 60))} min` : `${s.avg_task_hours} h`} />
        </dl>
      </section>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1" role="group" aria-label="Show">
          {(Object.keys(FILTERS) as Filter[]).map((f) => (
            <Button key={f} size="sm" variant={f === filter ? "secondary" : "ghost"} aria-pressed={f === filter} onClick={() => setFilter(f)}>
              {FILTERS[f].label}
            </Button>
          ))}
        </div>
        <select className={cn(selectClass, "w-full sm:w-60")} value={source} aria-label="Kind of work" onChange={(e) => setSource(e.target.value as typeof source)}>
          <option value="">Everything ({s.total})</option>
          <option value="task">Tasks ({s.by_source.task})</option>
          <option value="duty">Scheduled duties ({s.by_source.duty})</option>
          <option value="chat">Your chats ({s.by_source.chat})</option>
        </select>
      </div>

      {items.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing here with this filter.</p>
      ) : (
        <ul className="divide-y rounded-xl border" aria-label={`${agentName} work log`}>
          {items.map((i) => (
            <Row key={i.id} item={i} />
          ))}
        </ul>
      )}
    </div>
  );
}
