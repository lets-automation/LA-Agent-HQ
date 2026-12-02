"use client";

import useSWR from "swr";
import { LoadError } from "@/components/load-error";
import { Skeleton } from "@/components/ui/skeleton";
import { usd } from "@/lib/format";
import type { RunTimeline as Timeline, TimelineItem } from "@/lib/types";

export function ms(n: number): string {
  if (n < 1000) return `${n} ms`;
  const s = n / 1000;
  return s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
}

function colour(i: TimelineItem): string {
  if (i.status === "error") return "var(--status-critical)";
  return i.kind === "model" ? "var(--chart-series)" : "var(--muted-foreground)";
}

/** Where a run's time went: model calls and tool steps as bars on one time axis. */
export function RunTimeline({ id, live }: { id: number; live?: boolean }) {
  const { data, error: dataError, mutate: dataReload } = useSWR<Timeline>(`/api/runs/${id}/timeline`, { refreshInterval: live ? 2000 : 0 });
  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void dataReload()} />;
  if (!data) return <Skeleton className="h-24 w-full" />;
  if (data.items.length === 0) return <p className="text-xs text-muted-foreground">No timing recorded for this run.</p>;
  const span = Math.max(data.total_ms, ...data.items.map((i) => i.start_ms + i.ms), 1);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span>Total {ms(data.total_ms)}</span>
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2 rounded-sm" style={{ background: "var(--chart-series)" }} /> AI thinking {ms(data.model_ms)} ({data.calls} {data.calls === 1 ? "call" : "calls"},{" "}
          {data.tokens.toLocaleString()} tokens)
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2 rounded-sm" style={{ background: "var(--muted-foreground)" }} /> Tools {ms(data.tool_ms)}
        </span>
      </div>
      <ol className="space-y-1" aria-label="Run timeline">
        {data.items.map((i, n) => {
          const left = (i.start_ms / span) * 100;
          const width = Math.max((i.ms / span) * 100, 0.6);
          const title =
            i.kind === "model"
              ? `${i.label} · ${ms(i.ms)} · ${(i.input_tokens ?? 0).toLocaleString()} in / ${(i.output_tokens ?? 0).toLocaleString()} out${i.cost_usd ? ` · ${usd(i.cost_usd)}` : ""}`
              : `${i.summary || i.label} · ${ms(i.ms)}`;
          return (
            <li key={n} className="grid grid-cols-[8rem_1fr_4rem] items-center gap-2 text-[11px]" title={title}>
              <span className="truncate text-muted-foreground">{i.kind === "model" ? "AI call" : i.label}</span>
              <span className="relative h-3 rounded-sm bg-muted/50">
                <span className="absolute inset-y-0 rounded-sm" style={{ left: `${Math.min(left, 99.4)}%`, width: `${Math.min(width, 100 - Math.min(left, 99.4))}%`, background: colour(i) }} />
              </span>
              <span className="text-right text-muted-foreground tabular-nums">{ms(i.ms)}</span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
