"use client";

import { useRouter } from "next/navigation";
import useSWR from "swr";
import { AlertTriangle, Bell, CheckCheck, Info, OctagonAlert, Trash2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { api } from "@/lib/api";
import { ago } from "@/lib/format";
import type { AlertRow } from "@/lib/types";

const ICON = {
  info: { icon: Info, color: "var(--muted-foreground)" },
  warning: { icon: AlertTriangle, color: "var(--status-warning)" },
  critical: { icon: OctagonAlert, color: "var(--status-critical)" },
} as const;

/** Sidebar bell: budget warnings, plan limits, engine switches. Each alert can be removed (it will not come back). */
export function AlertsBell({ onNavigate }: { onNavigate?: () => void }) {
  const router = useRouter();
  const { data, mutate } = useSWR<{ alerts: AlertRow[]; unread: number }>("/api/alerts", { refreshInterval: 30_000 });
  const unread = data?.unread ?? 0;

  async function markAll() {
    await api("/api/alerts/read", { method: "POST", body: JSON.stringify({}) });
    await mutate();
  }

  async function remove(ids: number[] | null) {
    // Optimistic: hide right away, then confirm with the server.
    await mutate(
      async () => {
        await api("/api/alerts/dismiss", { method: "POST", body: JSON.stringify(ids ? { ids } : {}) });
        return undefined;
      },
      {
        optimisticData: (cur) => {
          const left = (cur?.alerts ?? []).filter((a) => ids !== null && !ids.includes(a.id));
          return { alerts: left, unread: left.filter((a) => !a.read).length };
        },
        populateCache: false,
        revalidate: true,
      },
    );
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={
          <Button variant="ghost" size="icon-sm" className="relative ml-auto" aria-label={unread ? `Alerts, ${unread} unread` : "Alerts"} />
        }
      >
        <Bell className="size-4" />
        {unread > 0 && (
          <span
            className="absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-[10px] font-medium text-white"
            style={{ background: "var(--status-critical)" }}
          >
            {unread > 9 ? "9+" : unread}
          </span>
        )}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-80">
        <DropdownMenuGroup>
          <DropdownMenuLabel className="flex items-center justify-between">
            Alerts
            <span className="flex items-center gap-3">
              {unread > 0 && (
                <button type="button" className="inline-flex items-center gap-1 text-xs font-normal text-muted-foreground hover:text-foreground" onClick={() => void markAll()}>
                  <CheckCheck className="size-3.5" /> Mark all read
                </button>
              )}
              {(data?.alerts.length ?? 0) > 0 && (
                <button type="button" className="inline-flex items-center gap-1 text-xs font-normal text-muted-foreground hover:text-foreground" onClick={() => void remove(null)}>
                  <Trash2 className="size-3.5" /> Clear all
                </button>
              )}
            </span>
          </DropdownMenuLabel>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        {!data?.alerts.length ? (
          <p className="px-2 py-6 text-center text-sm text-muted-foreground">No alerts. Budget and plan-limit warnings show up here.</p>
        ) : (
          <div className="max-h-96 overflow-y-auto">
            {data.alerts.map((a) => {
              const { icon: Icon, color } = ICON[a.level] ?? ICON.info;
              return (
                <DropdownMenuItem
                  key={a.id}
                  className="items-start gap-2.5 py-2"
                  onClick={() => {
                    if (!a.read) void api("/api/alerts/read", { method: "POST", body: JSON.stringify({ ids: [a.id] }) }).then(() => mutate());
                    if (a.link) {
                      router.push(a.link);
                      onNavigate?.();
                    }
                  }}
                >
                  <Icon className="mt-0.5 size-4 shrink-0" style={{ color }} aria-hidden />
                  <span className="min-w-0 flex-1">
                    <span className={`block text-sm ${a.read ? "text-muted-foreground" : "font-medium"}`}>{a.title}</span>
                    {a.body && <span className="block text-xs text-muted-foreground">{a.body}</span>}
                    <span className="block text-[11px] text-muted-foreground">{ago(a.created_at)}</span>
                  </span>
                  {!a.read && <span className="mt-1.5 size-2 shrink-0 rounded-full" style={{ background: "var(--chart-series)" }} aria-label="Unread" />}
                  <button
                    type="button"
                    className="-mt-0.5 -mr-1 shrink-0 rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
                    aria-label={`Remove alert: ${a.title}`}
                    title="Remove"
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      void remove([a.id]);
                    }}
                  >
                    <X className="size-3.5" />
                  </button>
                </DropdownMenuItem>
              );
            })}
          </div>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
