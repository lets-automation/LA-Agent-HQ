"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import useSWR, { useSWRConfig } from "swr";
import { CheckCircle2, ChevronDown, Circle, Clock, Loader2, Network, OctagonX, UserPlus } from "lucide-react";
import { toast } from "sonner";
import { ConfirmButton } from "@/components/confirm-button";
import { LoadError } from "@/components/load-error";
import { Skeleton } from "@/components/ui/skeleton";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import type { MissionRow, MissionStep } from "@/lib/types";

const STATE: Record<MissionStep["state"], { label: string; color: string; icon: typeof Circle; spin?: boolean }> = {
  waiting: { label: "Waiting for inputs", color: "var(--muted-foreground)", icon: Clock },
  waiting_hire: { label: "Waiting for your hire approval", color: "var(--status-warning)", icon: UserPlus },
  todo: { label: "Starting", color: "var(--chart-series)", icon: Loader2, spin: true },
  in_progress: { label: "Working", color: "var(--chart-series)", icon: Loader2, spin: true },
  review: { label: "Done", color: "var(--status-good)", icon: CheckCircle2 },
  reviewing: { label: "Chief is reviewing", color: "var(--chart-series)", icon: Loader2, spin: true },
  fixing: { label: "Fixing after review", color: "var(--status-warning)", icon: Loader2, spin: true },
  done: { label: "Done", color: "var(--status-good)", icon: CheckCircle2 },
  blocked: { label: "Blocked", color: "var(--status-critical)", icon: OctagonX },
  backlog: { label: "Waiting", color: "var(--muted-foreground)", icon: Clock },
};

const LIVE = new Set(["running", "synthesizing"]);

/** Live view of a team mission in the chat: each step, who's on it, its status, and the results as they come in. */
export function MissionCard({ missionId }: { missionId: number }) {
  const me = useMe();
  const { mutate } = useSWRConfig();
  const { data: m, error, mutate: reload } = useSWR<MissionRow>(`/api/missions/${missionId}`, {
    refreshInterval: (d) => (!d ? 15_000 : LIVE.has(d.status) ? 3000 : 0), // a failed load backs off instead of hammering
  });
  const [open, setOpen] = useState<number | null>(null);
  const [expanded, setExpanded] = useState(true);
  const wasLive = useRef<boolean | null>(null);

  // When the mission finishes, reload the chat so the Chief's final answer shows up right away.
  useEffect(() => {
    if (!m) return;
    const live = LIVE.has(m.status);
    if (wasLive.current && !live && m.conversation_id) void mutate(`/api/conversations/${m.conversation_id}`);
    wasLive.current = live;
  }, [m, mutate]);

  if (!m && error) return <LoadError error={error} what="this mission" onRetry={() => void reload()} />;
  if (!m) return <Skeleton className="h-32 w-full rounded-2xl" />;
  const pct = m.progress.total ? Math.round((m.progress.done / m.progress.total) * 100) : 0;
  const headline =
    m.status === "done"
      ? "Done: the final answer is below"
      : m.status === "synthesizing"
        ? `${m.lead?.name ?? "The Chief"} is combining everyone's work…`
        : m.status === "cancelled"
          ? "Cancelled"
          : `${m.progress.done} of ${m.progress.total} steps done`;

  return (
    <div className="rounded-2xl border bg-card text-sm">
      <button type="button" className="flex w-full items-start gap-3 p-3 text-left" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>
        <Network className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1">
          <span className="block text-xs text-muted-foreground">Team mission</span>
          <span className="block truncate font-medium">{m.title}</span>
          <span className="mt-1 flex items-center gap-2 text-xs text-muted-foreground" role="status">
            {LIVE.has(m.status) && <Loader2 className="size-3 animate-spin" />}
            {headline}
          </span>
        </span>
        <ChevronDown className={`mt-1 size-4 shrink-0 text-muted-foreground transition-transform ${expanded ? "rotate-180" : ""}`} />
      </button>
      <div className="mx-3 h-1.5 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="Mission progress">
        <div className="h-full rounded-full transition-[width] duration-500" style={{ width: `${m.status === "done" ? 100 : pct}%`, background: "var(--status-good)" }} />
      </div>
      {expanded && (
        <ol className="mt-2 divide-y border-t">
          {m.steps.map((s) => {
            const st = STATE[s.state] ?? STATE.waiting;
            const Icon = st.icon;
            return (
              <li key={s.task_id} className="px-3 py-2">
                <button type="button" className="flex w-full items-center gap-2.5 text-left" onClick={() => setOpen(open === s.n ? null : s.n)} disabled={!s.result && !s.review} aria-expanded={open === s.n}>
                  <Icon className={`size-4 shrink-0 ${st.spin ? "animate-spin" : ""}`} style={{ color: st.color }} aria-hidden />
                  <span className="w-5 shrink-0 text-xs text-muted-foreground tabular-nums">{s.n}.</span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">{s.title}</span>
                    <span className="block truncate text-xs text-muted-foreground">
                      {s.agent ? `${s.agent.avatar} ${s.agent.name}` : "New hire"} · {st.label}
                      {s.depends_on.length > 0 && s.state === "waiting" ? ` (needs step ${s.depends_on.join(", ")})` : ""}
                    </span>
                  </span>
                  {s.result && <ChevronDown className={`size-3.5 shrink-0 text-muted-foreground transition-transform ${open === s.n ? "rotate-180" : ""}`} />}
                </button>
                {open === s.n && s.result && (
                  <div className="mt-2 ml-12 space-y-1">
                    <p className="rounded-lg bg-muted p-2 text-xs whitespace-pre-wrap">{s.result}</p>
                    {s.review?.last && (
                      <p className="text-xs text-muted-foreground">
                        Chief&rsquo;s review{s.review.attempts ? ` (after ${s.review.attempts} fix round${s.review.attempts === 1 ? "" : "s"})` : ""}: {s.review.last}
                      </p>
                    )}
                    <Link href={`/tasks/${s.task_id}`} className="text-xs text-muted-foreground hover:underline">
                      Open the task
                    </Link>
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {me.role === "admin" && LIVE.has(m.status) && expanded && (
        <div className="flex justify-end border-t p-2">
          <ConfirmButton
            size="sm"
            variant="ghost"
            title={`Cancel the mission “${m.title}”?`}
            description="Steps not started yet are dropped; agents stop after their current step. Finished results are kept."
            confirmLabel="Cancel mission"
            onConfirm={() =>
              api(`/api/missions/${m.id}/cancel`, { method: "POST" })
                .then(() => mutate(`/api/missions/${m.id}`))
                .then(() => toast.success("Mission cancelled"))
                .catch((err) => toast.error(err instanceof ApiError ? err.message : "Couldn't cancel."))
            }
          >
            Cancel mission
          </ConfirmButton>
        </div>
      )}
    </div>
  );
}
