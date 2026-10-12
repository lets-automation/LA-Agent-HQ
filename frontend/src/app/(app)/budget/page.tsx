"use client";

import { useState } from "react";
import useSWR from "swr";
import { AlertTriangle, ChevronLeft, ChevronRight, OctagonAlert, Pencil, Table2 } from "lucide-react";
import { toast } from "sonner";
import { DailyChart } from "@/components/budget/daily-chart";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { compact, usd } from "@/lib/format";
import type { BudgetSummary } from "@/lib/types";

function shiftMonth(month: string, delta: number): string {
  const [y, m] = month.split("-").map(Number);
  const d = new Date(Date.UTC(y!, m! - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}

function monthLabel(month: string): string {
  const [y, m] = month.split("-").map(Number);
  return new Date(Date.UTC(y!, m! - 1, 1)).toLocaleDateString("en-IN", { month: "long", year: "numeric", timeZone: "UTC" });
}

/** Spend meter: series blue under 75%, then warning, then critical — always with icon + label. */
function Meter({ spent, limit }: { spent: number; limit: number | null }) {
  if (!limit) return <span className="text-xs text-muted-foreground">No limit</span>;
  const pct = Math.min(spent / limit, 1);
  const color = spent >= limit ? "var(--status-critical)" : pct >= 0.75 ? "var(--status-warning)" : "var(--chart-series)";
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted" role="meter" aria-valuenow={spent} aria-valuemax={limit} aria-label="Budget used">
      <div className="h-full rounded-full" style={{ width: `${pct * 100}%`, background: color }} />
    </div>
  );
}

export default function BudgetPage() {
  const me = useMe();
  const [month, setMonth] = useState<string | null>(null);
  const [showTable, setShowTable] = useState(false);
  const [editing, setEditing] = useState(false);
  const [limitText, setLimitText] = useState("");
  const { data, error, isLoading, mutate } = useSWR<BudgetSummary>(month ? `/api/budget?month=${month}` : "/api/budget", {
    refreshInterval: 30_000,
  });

  async function saveLimit() {
    const value = Number(limitText);
    if (!Number.isFinite(value) || value < 0) {
      toast.error("Enter a dollar amount, e.g. 90.");
      return;
    }
    try {
      await api("/api/company", { method: "PATCH", body: JSON.stringify({ monthly_budget_usd: value }) });
      setEditing(false);
      toast.success("Monthly budget updated.");
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't update the budget.");
    }
  }

  const current = data?.month ?? month;
  const pct = data && data.limit > 0 ? data.spent / data.limit : 0;

  return (
    <div className="mx-auto w-full max-w-5xl px-4 py-6 md:px-8 md:py-10">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">Budget</h1>
        {current && (
          <div className="flex items-center gap-1">
            <Button variant="ghost" size="icon-sm" aria-label="Previous month" onClick={() => setMonth(shiftMonth(current, -1))}>
              <ChevronLeft />
            </Button>
            <span className="min-w-32 text-center text-sm font-medium">{monthLabel(current)}</span>
            <Button variant="ghost" size="icon-sm" aria-label="Next month" onClick={() => setMonth(shiftMonth(current, 1))}>
              <ChevronRight />
            </Button>
          </div>
        )}
      </div>

      {error && <p className="mt-6 text-sm text-destructive">{error instanceof ApiError ? error.message : "Couldn't load the budget."}</p>}

      {isLoading || !data ? (
        <div className="mt-6 space-y-4">
          <Skeleton className="h-32 w-full rounded-2xl" />
          <Skeleton className="h-56 w-full rounded-2xl" />
        </div>
      ) : (
        <>
          <section className="mt-6 rounded-2xl border p-5">
            <p className="text-sm text-muted-foreground">Spent this month</p>
            <div className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <span className="text-5xl font-semibold tracking-tight tabular-nums">{usd(data.spent, 2)}</span>
              <span className="text-sm text-muted-foreground">of {usd(data.limit, 2)} limit · {compact(data.calls)} AI calls</span>
              {me.role === "admin" && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="ml-auto"
                  onClick={() => {
                    setLimitText(String(data.limit));
                    setEditing(true);
                  }}
                >
                  <Pencil /> Edit limit
                </Button>
              )}
            </div>
            <div className="mt-4">
              <Meter spent={data.spent} limit={data.limit} />
            </div>
            {pct >= 1 ? (
              <p className="mt-2 flex items-center gap-1.5 text-sm font-medium text-destructive">
                <OctagonAlert className="size-4" /> Budget used up — agents are stopped until you raise the limit or the month ends.
              </p>
            ) : pct >= 0.75 ? (
              <p className="mt-2 flex items-center gap-1.5 text-sm font-medium">
                <AlertTriangle className="size-4" style={{ color: "var(--status-warning)" }} /> {Math.round(pct * 100)}% of the budget used.
              </p>
            ) : (
              <p className="mt-2 text-sm text-muted-foreground">{usd(Math.max(data.limit - data.spent, 0), 2)} left.</p>
            )}
          </section>

          <section className="mt-6 rounded-2xl border p-5">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="font-medium">Spend per day</h2>
              <Button variant="ghost" size="sm" onClick={() => setShowTable((v) => !v)} aria-pressed={showTable}>
                <Table2 /> {showTable ? "Show chart" : "Show table"}
              </Button>
            </div>
            {showTable ? (
              <div className="max-h-72 overflow-y-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Day</TableHead>
                      <TableHead className="text-right">Spend</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.by_day.map((d) => (
                      <TableRow key={d.date}>
                        <TableCell>{d.date}</TableCell>
                        <TableCell className="text-right tabular-nums">{usd(d.cost, 4)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ) : (
              <DailyChart days={data.by_day} />
            )}
          </section>

          <div className="mt-6 grid gap-6 lg:grid-cols-2">
            <section className="rounded-2xl border p-5">
              <h2 className="mb-3 font-medium">Per agent</h2>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Agent</TableHead>
                    <TableHead className="w-28">Used</TableHead>
                    <TableHead className="text-right">Spend</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.by_agent.map((a) => (
                    <TableRow key={a.agent_id ?? "system"}>
                      <TableCell>
                        <span className="mr-1.5" aria-hidden>
                          {a.avatar}
                        </span>
                        {a.name}
                      </TableCell>
                      <TableCell>
                        <Meter spent={a.cost} limit={a.limit} />
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {usd(a.cost)}
                        {a.limit ? <span className="text-muted-foreground"> / {usd(a.limit, 0)}</span> : null}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </section>

            <section className="rounded-2xl border p-5">
              <h2 className="mb-3 font-medium">Per model</h2>
              {data.by_model.length === 0 ? (
                <p className="text-sm text-muted-foreground">No AI calls this month yet.</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Model</TableHead>
                      <TableHead className="text-right">Tokens in / out</TableHead>
                      <TableHead className="text-right">Spend</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.by_model.map((m) => (
                      <TableRow key={m.model}>
                        <TableCell className="font-mono text-xs">{m.model}</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {compact(m.input_tokens)} / {compact(m.output_tokens)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{usd(m.cost)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
              {data.by_task.length > 0 && (
                <>
                  <h2 className="mt-6 mb-3 font-medium">Most expensive tasks</h2>
                  <Table>
                    <TableBody>
                      {data.by_task.map((t) => (
                        <TableRow key={t.task_id}>
                          <TableCell className="truncate">{t.title ?? `Task #${t.task_id}`}</TableCell>
                          <TableCell className="text-right tabular-nums">{usd(t.cost)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </>
              )}
            </section>
          </div>
        </>
      )}

      <Dialog open={editing} onOpenChange={setEditing}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Monthly AI budget</DialogTitle>
            <DialogDescription>Every agent stops making AI calls once the company has spent this much in a month.</DialogDescription>
          </DialogHeader>
          <form
            className="flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              void saveLimit();
            }}
          >
            <div className="flex items-center gap-2">
              <span className="text-muted-foreground">$</span>
              <Input inputMode="decimal" value={limitText} onChange={(e) => setLimitText(e.target.value)} autoFocus aria-label="Monthly budget in USD" />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setEditing(false)}>
                Cancel
              </Button>
              <Button type="submit">Save</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
