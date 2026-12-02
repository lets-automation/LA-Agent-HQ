"use client";

import Link from "next/link";
import useSWR, { useSWRConfig } from "swr";
import { AlertTriangle, Ban, ChevronDown, Clock, FileWarning, OctagonX, RotateCcw, ShieldAlert, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { AttentionData } from "@/lib/types";

function untilText(iso: string | null): string {
  if (!iso) return "soon";
  const m = Math.max(0, Math.round((new Date(iso).getTime() - Date.now()) / 60000));
  return m <= 0 ? "now" : `in ${m} min`;
}

export type AttentionKind = "failed_run" | "blocked_task" | "failed_approval" | "stuck_run" | "failed_doc";
export type AttentionItem = {
  key: string;
  kind: AttentionKind;
  title: string;
  detail: string;
  at: string | null;
  link?: { href: string; label: string };
  retryRunId?: number;
};

export const ATTENTION_ICON: Record<AttentionKind, { icon: LucideIcon; color: string }> = {
  failed_run: { icon: OctagonX, color: "var(--status-critical)" },
  blocked_task: { icon: Ban, color: "var(--status-warning)" },
  failed_approval: { icon: ShieldAlert, color: "var(--status-critical)" },
  stuck_run: { icon: Clock, color: "var(--status-warning)" },
  failed_doc: { icon: FileWarning, color: "var(--status-critical)" },
};

/** Everything stuck, as plain-language items (shared by Activity → Needs attention and the Today page). */
export function attentionItems(data: AttentionData): AttentionItem[] {
  return [
    ...data.failed_runs.map((r) => ({
      key: `run-${r.id}`,
      kind: "failed_run" as const,
      title: `${r.agent}: ${r.trigger} run failed${r.attempt > 1 ? ` after ${r.attempt} tries` : ""}`,
      detail: r.error,
      at: r.at,
      link: r.task_id ? { href: `/tasks/${r.task_id}`, label: `task #${r.task_id}` } : undefined,
      retryRunId: r.id,
    })),
    ...data.blocked_tasks.map((t) => ({
      key: `task-${t.id}`,
      kind: "blocked_task" as const,
      title: `Blocked: ${t.title}`,
      detail: `${t.agent ?? "unassigned"}${t.reason ? ` · ${t.reason}` : ""}`,
      at: null,
      link: { href: `/tasks/${t.id}`, label: "Open task" },
    })),
    ...data.failed_approvals.map((a) => ({
      key: `ap-${a.id}`,
      kind: "failed_approval" as const,
      title: `Approved action failed (#${a.id})`,
      detail: [a.preview, a.result].filter(Boolean).join(" · "),
      at: null,
      link: { href: "/approvals", label: "Approvals" },
    })),
    ...data.stuck_runs.map((r) => ({
      key: `stuck-${r.id}`,
      kind: "stuck_run" as const,
      title: `${r.agent}: a ${r.trigger} run has been waiting since ${ago(r.queued_at)}`,
      detail: "Is the worker running?",
      at: null,
    })),
    ...data.failed_docs.map((d) => ({
      key: `doc-${d.id}`,
      kind: "failed_doc" as const,
      title: `Knowledge document failed: ${d.title}`,
      detail: d.error,
      at: null,
      link: { href: "/knowledge", label: "Knowledge" },
    })),
  ];
}

/** Retry a failed run now; refreshes Activity and Today. */
export function useRetryRun() {
  const { mutate } = useSWRConfig();
  return async (id: number) => {
    try {
      await api(`/api/runs/${id}/retry`, { method: "POST" });
      toast.success("Retrying now");
      await mutate((k) => k === "/api/attention" || k === "/api/today");
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't retry.");
    }
  };
}

/** Activity → Needs attention: things that are stuck and won't fix themselves, plus retries in progress. */
export function NeedsAttention() {
  const me = useMe();
  const { data } = useSWR<AttentionData>("/api/attention", { refreshInterval: 20_000 });
  const retry = useRetryRun();
  const [open, setOpen] = useState(true);
  if (!data || (data.total === 0 && data.retrying.length === 0)) return null;

  const row = "flex flex-wrap items-start justify-between gap-2 py-2 text-sm";
  return (
    <section
      className="mt-6 rounded-2xl border p-4"
      style={{ borderColor: data.total ? "color-mix(in oklab, var(--status-warning) 45%, transparent)" : undefined }}
      aria-label="Needs attention"
    >
      <button type="button" className="flex w-full items-center gap-2 text-left" onClick={() => setOpen(!open)} aria-expanded={open}>
        <AlertTriangle className="size-4" style={{ color: data.total ? "var(--status-warning)" : "var(--muted-foreground)" }} />
        <span className="font-medium">Needs attention</span>
        <span className="text-sm text-muted-foreground">
          {data.total ? `${data.total} item${data.total === 1 ? "" : "s"}` : "nothing stuck"}
          {data.retrying.length ? ` · ${data.retrying.length} retrying by itself` : ""}
        </span>
        <ChevronDown className={`ml-auto size-4 text-muted-foreground transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div className="mt-2 divide-y">
          {attentionItems(data).map((item) => {
            const { icon: Icon, color } = ATTENTION_ICON[item.kind];
            return (
              <div key={item.key} className={row}>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5 font-medium">
                    <Icon className="size-3.5 shrink-0" style={{ color }} /> {item.title}
                  </span>
                  <span className="block text-xs text-muted-foreground">
                    {item.detail}
                    {item.at ? ` · ${ago(item.at)}` : ""}
                  </span>
                </span>
                <span className="flex items-center gap-3">
                  {item.link && (
                    <Link href={item.link.href} className="text-xs text-muted-foreground hover:underline">
                      {item.link.label}
                    </Link>
                  )}
                  {item.retryRunId && me.role === "admin" && (
                    <Button size="sm" variant="outline" onClick={() => void retry(item.retryRunId!)}>
                      <RotateCcw className="size-3.5" /> Retry now
                    </Button>
                  )}
                </span>
              </div>
            );
          })}
          {data.retrying.map((r) => (
            <div key={`retry-${r.id}`} className={`${row} text-muted-foreground`}>
              <span className="flex items-center gap-1.5">
                <RotateCcw className="size-3.5" /> {r.agent}: retrying {untilText(r.retry_at)} (try {r.attempt + 1}) · {r.error}
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
