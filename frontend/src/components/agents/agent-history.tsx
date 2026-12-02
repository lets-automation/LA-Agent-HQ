"use client";

import { useState } from "react";
import useSWR from "swr";
import { History, RotateCcw } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { useAgents } from "@/hooks/use-agents";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { AgentRevisionRow } from "@/lib/types";

const LABEL: Record<string, string> = {
  name: "Name",
  title: "Title",
  role_description: "Role",
  system_prompt: "Instructions",
  model: "Model",
  tools: "Tools",
  heartbeat_cron: "Heartbeat",
  duties: "Duties",
  monthly_budget_usd: "Monthly budget",
  manager_id: "Reports to",
  avatar: "Avatar",
};

function show(value: unknown, field: string, names: Map<number, string>): string {
  if (value === null || value === undefined || value === "") return "—";
  if (field === "manager_id") return names.get(Number(value)) ?? "the Board";
  if (field === "monthly_budget_usd") return `$${Number(value).toFixed(2)}`;
  if (field === "tools" && Array.isArray(value)) return value.join(", ") || "none";
  if (field === "duties" && Array.isArray(value)) return value.map((d) => (d as { name?: string }).name ?? "duty").join(", ") || "none";
  return typeof value === "string" ? value : JSON.stringify(value);
}

function who(changedBy: string, names: Map<number, string>): string {
  const [kind, id] = changedBy.split(":");
  if (kind === "agent") return names.get(Number(id)) ?? "an agent";
  if (kind === "user" || kind === "human") return "the Board";
  return "the system";
}

/** Every saved version of the agent's setup, with what changed, who changed it and a one-click restore. */
export function AgentHistory({ agentId, canRestore, onRestored }: { agentId: number; canRestore: boolean; onRestored: () => void }) {
  const { data, mutate, error: dataError } = useSWR<AgentRevisionRow[]>(`/api/agents/${agentId}/revisions`);
  const { data: agents } = useAgents();
  const [confirm, setConfirm] = useState<AgentRevisionRow | null>(null);
  const [busy, setBusy] = useState(false);
  const names = new Map((agents ?? []).map((a) => [a.id, a.name]));

  async function restore(rev: AgentRevisionRow) {
    setBusy(true);
    try {
      await api(`/api/agents/${agentId}/revisions/${rev.version}/restore`, { method: "POST" });
      toast.success(`Version ${rev.version} restored`);
      setConfirm(null);
      await mutate();
      onRestored();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't restore that version.");
    } finally {
      setBusy(false);
    }
  }

  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void mutate()} />;

  if (!data) return <Skeleton className="h-40 w-full" />;
  if (!data.length) return <EmptyState icon={History} title="No history yet" description="Changes to this agent's setup will be listed here." />;
  const latest = data[0].version;
  return (
    <>
      <ol className="space-y-3">
        {data.map((rev) => (
          <li key={rev.id} className="rounded-xl border p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p className="text-sm font-medium">
                  Version {rev.version}
                  {rev.version === latest && <span className="ml-2 text-xs font-normal text-muted-foreground">current</span>}
                </p>
                <p className="text-xs text-muted-foreground">
                  {rev.reason || "Changed"} · by {who(rev.changed_by, names)} · {ago(rev.created_at)}
                </p>
              </div>
              {canRestore && rev.version !== latest && (
                <Button size="sm" variant="outline" onClick={() => setConfirm(rev)}>
                  <RotateCcw className="size-4" /> Restore
                </Button>
              )}
            </div>
            {Object.keys(rev.changes).length > 0 && (
              <dl className="mt-3 space-y-2 text-sm">
                {Object.entries(rev.changes).map(([field, ch]) => (
                  <div key={field}>
                    <dt className="text-xs font-medium text-muted-foreground">{LABEL[field] ?? field}</dt>
                    {field === "system_prompt" || field === "role_description" ? (
                      <dd className="mt-1 grid gap-2 md:grid-cols-2">
                        <pre className="max-h-40 overflow-auto rounded-lg bg-muted/60 p-2 text-xs whitespace-pre-wrap line-through decoration-muted-foreground/50">
                          {show(ch.old, field, names)}
                        </pre>
                        <pre className="max-h-40 overflow-auto rounded-lg bg-muted p-2 text-xs whitespace-pre-wrap">{show(ch.new, field, names)}</pre>
                      </dd>
                    ) : (
                      <dd>
                        <span className="text-muted-foreground line-through">{show(ch.old, field, names)}</span> → {show(ch.new, field, names)}
                      </dd>
                    )}
                  </div>
                ))}
              </dl>
            )}
          </li>
        ))}
      </ol>

      <Dialog open={confirm !== null} onOpenChange={(o) => !o && setConfirm(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Restore version {confirm?.version}?</DialogTitle>
            <DialogDescription>
              The agent&rsquo;s setup goes back to how it was in version {confirm?.version}. This is saved as a new version, so you can undo it the same way.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirm(null)}>
              Cancel
            </Button>
            <Button disabled={busy} onClick={() => confirm && void restore(confirm)}>
              Restore
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
