"use client";

import { useState } from "react";
import useSWR from "swr";
import { LoadError } from "@/components/load-error";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ms } from "@/components/runs/run-timeline";
import { compact, usd } from "@/lib/format";
import type { UsageAnalytics as Analytics } from "@/lib/types";

const GROUPS = { person: "Person", mission: "Mission", agent: "Agent", purpose: "Kind of work", engine: "Engine" } as const;
type Group = keyof typeof GROUPS;

/** Who and what used the AI this month. Tokens are the shared measure: plan (subscription) calls cost $0 but still count. */
export function UsageAnalytics({ month }: { month: string | null }) {
  const [group, setGroup] = useState<Group>("person");
  const { data, error: dataError, mutate: dataReload } = useSWR<Analytics>(month ? `/api/budget/analytics?month=${month}` : "/api/budget/analytics", { refreshInterval: 60_000 });
  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void dataReload()} />;
  if (!data) return <Skeleton className="h-56 w-full rounded-2xl" />;
  const rows = data[group];
  const top = Math.max(...rows.map((r) => r.tokens), 1);
  return (
    <section className="mt-6 rounded-2xl border p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-medium">Usage</h2>
        <div className="flex flex-wrap gap-1" role="group" aria-label="Group usage by">
          {(Object.keys(GROUPS) as Group[]).map((g) => (
            <Button key={g} size="sm" variant={g === group ? "secondary" : "ghost"} aria-pressed={g === group} onClick={() => setGroup(g)}>
              {GROUPS[g]}
            </Button>
          ))}
        </div>
      </div>
      <dl className="mt-4 grid grid-cols-3 gap-3 text-sm">
        <div>
          <dt className="text-muted-foreground">AI calls</dt>
          <dd className="text-2xl font-semibold tabular-nums">{compact(data.total.calls)}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Tokens</dt>
          <dd className="text-2xl font-semibold tabular-nums">{compact(data.total.tokens)}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Avg. call time</dt>
          <dd className="text-2xl font-semibold tabular-nums">{data.total.avg_ms ? ms(data.total.avg_ms) : "–"}</dd>
        </div>
      </dl>
      {rows.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">No AI calls this month yet.</p>
      ) : (
        <ul className="mt-4 space-y-2" aria-label={`Usage by ${GROUPS[group].toLowerCase()}`}>
          {rows.map((r) => (
            <li key={String(r.key)} className="grid grid-cols-[minmax(0,10rem)_1fr_auto] items-center gap-3 text-sm">
              <span className="truncate" title={r.label}>
                {r.label}
              </span>
              <span className="h-2 rounded-full bg-muted">
                <span className="block h-2 rounded-full" style={{ width: `${Math.max((r.tokens / top) * 100, 1)}%`, background: "var(--chart-series)" }} />
              </span>
              <span className="text-right text-xs text-muted-foreground tabular-nums">
                {compact(r.tokens)} tokens · {r.calls} calls · {usd(r.cost)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
