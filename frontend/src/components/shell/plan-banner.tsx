"use client";

import Link from "next/link";
import useSWR from "swr";
import { Gauge } from "lucide-react";
import { useMe } from "@/hooks/use-me";
import type { PlanGuard } from "@/lib/types";

/** Shown while the active subscription plan is nearly used up, out, or agents are on a fallback engine. */
export function PlanBanner() {
  const me = useMe();
  const { data: g } = useSWR<PlanGuard>("/api/engines/guard", { refreshInterval: 60_000 });
  if (!g || g.level === "ok" || g.level === "warning") return null;
  const pct = `${Math.round(g.used_percent)}%`;
  const until = g.resets_local ? ` until ${g.resets_local} IST` : "";
  const text =
    g.level === "fallback"
      ? `Your ${g.active_name} is at ${pct} of its ${g.window?.toLowerCase() ?? "usage"} limit, so agents are using the ${g.engine_name}${until}.`
      : g.level === "limited"
        ? `Your ${g.active_name}'s usage limit is reached${until}. Agents can't work until it resets or a fallback is set.`
        : `Your ${g.active_name} is at ${pct}, so heartbeats and duties are paused${until}. Chats and tasks you give still run.`;
  const critical = g.level === "limited";
  return (
    <div
      role="status"
      className="flex flex-wrap items-center gap-2 border-b px-4 py-2 text-sm"
      style={{ background: `color-mix(in oklab, ${critical ? "var(--status-critical)" : "var(--status-warning)"} 12%, transparent)` }}
    >
      <Gauge className="size-4 shrink-0" style={{ color: critical ? "var(--status-critical)" : "var(--status-warning)" }} />
      <span>{text}</span>
      {me.role === "admin" && (
        <Link href="/settings" className="ml-auto text-sm font-medium underline-offset-4 hover:underline">
          AI engine settings
        </Link>
      )}
    </div>
  );
}
