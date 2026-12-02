"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Plus, UserPlus } from "lucide-react";
import { toast } from "sonner";
import { AgentForm, EMPTY_SPEC } from "@/components/agents/agent-form";
import { AgentStatusBadge } from "@/components/agents/agent-status";
import { Meter } from "@/components/budget/meter";
import { AgentStateBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { useAgents, useApprovalsSummary } from "@/hooks/use-agents";
import { useMe } from "@/hooks/use-me";
import { useToday } from "@/hooks/use-today";
import { api, ApiError } from "@/lib/api";
import { describeCron } from "@/lib/cron";
import { ago, usd } from "@/lib/format";
import type { Agent, AgentSpec, TodayData } from "@/lib/types";

type Live = TodayData["team"][number];

function AgentCard({ a, live, tz }: { a: Agent; live?: Live; tz?: string }) {
  const next = live?.next_at
    ? new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: tz }).format(new Date(live.next_at))
    : null;
  return (
    <Link href={`/agents/${a.id}`} className="group flex flex-col rounded-2xl border bg-card p-4 transition-colors hover:border-foreground/20 hover:bg-muted/30">
      <div className="flex items-start gap-3">
        <div className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-muted text-2xl" aria-hidden>
          {a.avatar}
        </div>
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium">{a.name}</p>
          <p className="truncate text-sm text-muted-foreground" title={a.title}>
            {a.title}
          </p>
        </div>
        {live && a.status === "active" ? <AgentStateBadge state={live.state} /> : <AgentStatusBadge agent={a} />}
      </div>
      {(live?.doing || (live?.waiting_on_you ?? 0) > 0) && (
        <div className="mt-3 space-y-1 text-sm">
          {live?.doing && (
            <p className="flex items-center gap-2">
              <span className="size-1.5 shrink-0 animate-pulse rounded-full" style={{ background: "var(--status-working)" }} aria-hidden />
              <span className="truncate" title={live.doing}>
                <span className="text-muted-foreground">Now:</span> {live.doing}
              </span>
            </p>
          )}
          {live && live.waiting_on_you > 0 && (
            <p className="flex items-center gap-2">
              <span className="size-1.5 shrink-0 rounded-full" style={{ background: "var(--status-warning)" }} aria-hidden />
              <span>
                <span className="text-muted-foreground">Needs you:</span> {live.waiting_on_you} {live.waiting_on_you === 1 ? "item" : "items"}
              </span>
            </p>
          )}
        </div>
      )}
      <dl className="mt-4 grid grid-cols-2 gap-x-3 gap-y-2 text-sm">
        <div>
          <dt className="text-xs text-muted-foreground">Reports to</dt>
          <dd className="truncate">{a.manager_name ?? "Board"}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Last run</dt>
          <dd>{ago(a.last_run_at)}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Heartbeat</dt>
          <dd>{describeCron(a.heartbeat_cron)}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Next today</dt>
          <dd>{next ?? "Nothing scheduled"}</dd>
        </div>
      </dl>
      <div className="mt-4 space-y-1.5">
        <div className="flex justify-between text-xs">
          <span className="text-muted-foreground">Budget this month</span>
          <span className="tabular-nums">
            {usd(a.spent_usd)} / {usd(a.monthly_budget_usd, 0)}
          </span>
        </div>
        <Meter spent={a.spent_usd} limit={a.monthly_budget_usd} />
      </div>
      <p className="mt-3 text-xs text-muted-foreground">
        {a.tools.length} tools
        {a.duties.length > 0 && (
          <>
            {" "}
            · {a.duties.length} scheduled dut
            {a.duties.length === 1 ? "y" : "ies"}
          </>
        )}{" "}
        · model and setup in Details
      </p>
    </Link>
  );
}

export default function AgentsPage() {
  usePageTitle("Agents");
  const me = useMe();
  const router = useRouter();
  const { data: agents, error, isLoading, mutate } = useAgents();
  const pending = useApprovalsSummary().data?.hires ?? 0;
  const today = useToday().data;
  const live = new Map(today?.team.map((m) => [m.id, m]));
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const chief = agents?.find((a) => a.is_chief);

  async function create(spec: AgentSpec) {
    setBusy(true);
    try {
      const agent = await api<Agent>("/api/agents", { method: "POST", body: JSON.stringify(spec) });
      toast.success(`${agent.name} has joined the team.`);
      setAdding(false);
      await mutate();
      router.push(`/agents/${agent.id}`);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't add the agent.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto w-full max-w-6xl px-4 py-6 md:px-8 md:py-10">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Agents</h1>
          {agents && <p className="text-sm text-muted-foreground">{agents.length} of 15 seats filled</p>}
        </div>
        {me.role === "admin" && (
          <Button onClick={() => setAdding(true)}>
            <Plus /> Add agent
          </Button>
        )}
      </div>

      {pending > 0 && (
        <Link href="/approvals" className="mt-6 flex items-center gap-3 rounded-2xl border border-amber-500/40 bg-amber-500/5 p-4 text-sm hover:bg-amber-500/10">
          <UserPlus className="size-5" />
          <span>
            <span className="font-medium">
              {pending} hire proposal{pending === 1 ? "" : "s"}
            </span>{" "}
            waiting for your approval.
          </span>
          <span className="ml-auto text-muted-foreground">Review →</span>
        </Link>
      )}

      {error && <p className="mt-6 text-sm text-destructive">{error instanceof ApiError ? error.message : "Couldn't load agents."}</p>}
      <div className="mt-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {isLoading
          ? Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-60 rounded-2xl" />)
          : agents?.map((a) => <AgentCard key={a.id} a={a} live={live.get(a.id)} tz={today?.timezone} />)}
      </div>

      <Dialog open={adding} onOpenChange={setAdding}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Add an agent</DialogTitle>
            <DialogDescription>You&rsquo;re the Board, so this hires directly. The Chief can also propose hires for you to approve.</DialogDescription>
          </DialogHeader>
          {adding && (
            <AgentForm
              initial={{ ...EMPTY_SPEC, manager_id: chief?.id ?? null }}
              submitLabel="Add agent"
              busy={busy}
              onCancel={() => setAdding(false)}
              onSubmit={(spec) => void create(spec)}
            />
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
