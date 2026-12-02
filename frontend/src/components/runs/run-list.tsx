"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { AlertCircle, Check, CheckCircle2, CircleSlash, Clock, Loader2, XCircle } from "lucide-react";
import { LoadError } from "@/components/load-error";
import { Markdown } from "@/components/chat/markdown";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { RunTimeline } from "@/components/runs/run-timeline";
import { ago, plainText, usd } from "@/lib/format";
import type { RunRow } from "@/lib/types";

const TRIGGER: Record<string, string> = {
  chat: "Chat",
  task: "Task",
  inbox: "Inbox",
  heartbeat: "Heartbeat",
  duty: "Scheduled duty",
  manual: "Manual",
  mission: "Mission",
};

export function RunStatusIcon({ status }: { status: RunRow["status"] }) {
  switch (status) {
    case "running":
      return <Loader2 className="size-4 animate-spin" style={{ color: "var(--chart-series)" }} aria-label="Running" />;
    case "queued":
      return <Clock className="size-4 text-muted-foreground" aria-label="Queued" />;
    case "succeeded":
      return <CheckCircle2 className="size-4" style={{ color: "var(--status-good)" }} aria-label="Succeeded" />;
    case "failed":
      return <XCircle className="size-4" style={{ color: "var(--status-critical)" }} aria-label="Failed" />;
    default:
      return <CircleSlash className="size-4 text-muted-foreground" aria-label="Skipped" />;
  }
}

function duration(r: RunRow): string {
  if (!r.started_at) return "";
  const end = r.finished_at ? new Date(r.finished_at).getTime() : Date.now();
  const s = Math.max(0, Math.round((end - new Date(r.started_at).getTime()) / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

function RunDetail({ id }: { id: number }) {
  const { data: run, error: runError, mutate: runReload } = useSWR<RunRow>(`/api/runs/${id}`, { refreshInterval: (d) => (d && (d.status === "running" || d.status === "queued") ? 2000 : 0) });
  if (!run && runError) return <LoadError error={runError} onRetry={() => void runReload()} />;
  if (!run) return <Skeleton className="h-40 w-full" />;
  return (
    <div className="space-y-4 text-sm">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1">
          <RunStatusIcon status={run.status} /> {run.status}
        </span>
        <span>{TRIGGER[run.trigger] ?? run.trigger}</span>
        {run.task_id && (
          <Link href={`/tasks/${run.task_id}`} className="underline">
            Task #{run.task_id}
          </Link>
        )}
        <span>{duration(run)}</span>
        <span>{usd(run.cost_usd)}</span>
      </div>
      {run.note && <p className="rounded-lg bg-muted/50 p-2 text-xs">{run.note}</p>}
      {run.status !== "queued" && run.status !== "skipped" && (
        <div>
          <p className="mb-2 text-xs font-medium text-muted-foreground">Timeline</p>
          <RunTimeline id={run.id} live={run.status === "running"} />
        </div>
      )}
      <div>
        <p className="mb-2 text-xs font-medium text-muted-foreground">Steps</p>
        {(run.step_list ?? []).length === 0 ? (
          <p className="text-xs text-muted-foreground">No tool steps.</p>
        ) : (
          <ol className="space-y-1.5 border-l pl-3">
            {run.step_list!.map((s) => (
              <li key={s.id} className="text-xs">
                <div className="flex items-start gap-2">
                  {s.status === "error" ? (
                    <AlertCircle className="mt-0.5 size-3 shrink-0" style={{ color: "var(--status-critical)" }} />
                  ) : (
                    <Check className="mt-0.5 size-3 shrink-0" style={{ color: "var(--status-good)" }} />
                  )}
                  <span className="break-words">{s.summary}</span>
                </div>
                {(s.input || s.output) && (
                  <details className="mt-1 ml-5 text-muted-foreground">
                    <summary className="cursor-pointer select-none">Details</summary>
                    {s.input && <pre className="mt-1 overflow-x-auto rounded-md bg-muted p-2 font-mono text-[11px] whitespace-pre-wrap">{s.input}</pre>}
                    {s.output && <pre className="mt-1 overflow-x-auto rounded-md bg-muted p-2 font-mono text-[11px] whitespace-pre-wrap">{s.output}</pre>}
                  </details>
                )}
              </li>
            ))}
          </ol>
        )}
      </div>
      {run.error && <p className="rounded-lg border border-destructive/30 bg-destructive/5 p-2 text-destructive">{run.error}</p>}
      {run.summary && (
        <div>
          <p className="mb-2 text-xs font-medium text-muted-foreground">Outcome</p>
          <div className="max-h-80 overflow-y-auto rounded-lg border p-3">
            <Markdown>{run.summary}</Markdown>
          </div>
        </div>
      )}
    </div>
  );
}

/** Table of runs; click one for its full step log. */
export function RunList({ runs, showAgent, error, onRetry }: { runs: RunRow[] | undefined; showAgent?: boolean; error?: unknown; onRetry?: () => void }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!runs && error) return <LoadError error={error} what="runs" onRetry={onRetry} />;
  if (!runs) return <Skeleton className="h-32 w-full rounded-xl" />;
  if (runs.length === 0) return <p className="text-sm text-muted-foreground">No runs yet.</p>;
  return (
    <>
      <ul className="divide-y rounded-xl border">
        {runs.map((r) => (
          <li key={r.id}>
            <button type="button" disabled={r.private} title={r.private ? "Private chat: only its owner can open it" : undefined} onClick={() => setOpen(r.id)} className="flex w-full items-start gap-3 p-3 text-left text-sm hover:bg-muted/40 disabled:cursor-default disabled:hover:bg-transparent">
              <span className="mt-0.5">
                <RunStatusIcon status={r.status} />
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
                  {showAgent && (
                    <span className="font-medium text-foreground">
                      {r.agent_avatar} {r.agent_name}
                    </span>
                  )}
                  <span>{TRIGGER[r.trigger] ?? r.trigger}</span>
                  {r.task_id && <span>· task #{r.task_id}</span>}
                  <span>· {ago(r.created_at)}</span>
                  {r.steps > 0 && <span>· {r.steps} steps</span>}
                </span>
                <span className="mt-0.5 line-clamp-2 block">{r.error ?? (plainText(r.summary) || (r.status === "skipped" ? "Nothing to do — no AI call made." : "…"))}</span>
              </span>
              <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{r.cost_usd > 0 ? usd(r.cost_usd) : ""}</span>
            </button>
          </li>
        ))}
      </ul>
      <Dialog open={open !== null} onOpenChange={(o) => !o && setOpen(null)}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Run #{open}</DialogTitle>
            <DialogDescription>Every action the agent took, in order.</DialogDescription>
          </DialogHeader>
          {open !== null && <RunDetail id={open} />}
        </DialogContent>
      </Dialog>
    </>
  );
}
