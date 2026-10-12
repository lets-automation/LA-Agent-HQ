"use client";

import useSWR from "swr";
import { AlertTriangle, CheckCircle2, CircleSlash, XCircle } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { ago } from "@/lib/format";

type Check = { ok: boolean; [key: string]: unknown };
type Health = {
  status: "ok" | "degraded" | "down";
  version: string;
  uptime_s: number;
  checks: Record<"database" | "redis" | "scheduler" | "disk" | "backup", Check>;
  runs: { queued: number; running: number; succeeded_24h: number; failed_24h: number };
  approvals_pending: number;
  knowledge_failed: number;
};

function Row({ label, ok, detail, notNeeded }: { label: string; ok: boolean; detail: string; notNeeded?: boolean }) {
  const Icon = notNeeded ? CircleSlash : ok ? CheckCircle2 : XCircle;
  return (
    <li className="flex items-start gap-2.5 py-2 text-sm">
      <Icon
        className="mt-0.5 size-4 shrink-0"
        style={{ color: notNeeded ? "var(--muted-foreground)" : ok ? "var(--status-good)" : "var(--status-critical)" }}
        aria-label={notNeeded ? "Not needed" : ok ? "OK" : "Problem"}
      />
      <span className="w-28 shrink-0 font-medium">{label}</span>
      <span className="min-w-0 text-muted-foreground">{detail}</span>
    </li>
  );
}

function uptime(s: number): string {
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h`;
  return `${Math.floor(s / 86400)} d`;
}

/** Admin health dashboard: database, Redis, scheduler/worker, disk, backups, run backlog. */
export function SystemHealth() {
  const { data: h, error } = useSWR<Health>("/api/health/details", { refreshInterval: 20_000 });
  if (error) return <p className="text-sm text-destructive">Couldn&rsquo;t load health details.</p>;
  if (!h) return <Skeleton className="h-48 w-full" />;
  const c = h.checks;
  const banner =
    h.status === "ok"
      ? { icon: CheckCircle2, text: "All systems normal", color: "var(--status-good)" }
      : h.status === "degraded"
        ? { icon: AlertTriangle, text: "Working, but something needs attention", color: "var(--status-warning)" }
        : { icon: XCircle, text: "Not working properly", color: "var(--status-critical)" };
  const Banner = banner.icon;
  return (
    <div>
      <p className="flex items-center gap-2 text-sm font-medium" role="status">
        <Banner className="size-4" style={{ color: banner.color }} /> {banner.text}
        <span className="font-normal text-muted-foreground">
          · version {h.version} · up {uptime(h.uptime_s)}
        </span>
      </p>
      <ul className="mt-3 divide-y" aria-label="Health checks">
        <Row label="Database" ok={c.database.ok} detail={c.database.ok ? `responding in ${c.database.ms} ms` : "not reachable"} />
        <Row
          label="Redis"
          ok={c.redis.ok}
          notNeeded={!c.redis.ok && !c.redis.needed}
          detail={c.redis.ok ? `responding in ${c.redis.ms} ms` : c.redis.needed ? "not reachable — agents can't run" : "not used (runs execute in the API process)"}
        />
        <Row
          label="Heartbeats"
          ok={c.scheduler.ok}
          notNeeded={!c.scheduler.enabled}
          detail={
            !c.scheduler.enabled
              ? "scheduler switched off"
              : c.scheduler.last_tick
                ? `last tick ${ago(String(c.scheduler.last_tick))} (${c.scheduler.mode === "worker" ? "worker container" : "API process"})`
                : "no tick yet — is the worker running?"
          }
        />
        <Row label="Disk" ok={c.disk.ok} detail={`${c.disk.free_gb} GB free of ${c.disk.total_gb} GB`} />
        <Row
          label="Backups"
          ok={c.backup.ok}
          detail={c.backup.last_at ? `last ${ago(String(c.backup.last_at))} (${c.backup.file})${c.backup.note ? ` — ${c.backup.note}` : ""}` : String(c.backup.note)}
        />
        <Row
          label="Agent runs"
          ok={h.runs.failed_24h === 0}
          detail={`${h.runs.running} running, ${h.runs.queued} queued · last 24 h: ${h.runs.succeeded_24h} succeeded, ${h.runs.failed_24h} failed`}
        />
        <Row
          label="Knowledge"
          ok={h.knowledge_failed === 0}
          detail={h.knowledge_failed ? `${h.knowledge_failed} document(s) failed to index` : "all documents indexed"}
        />
      </ul>
    </div>
  );
}
