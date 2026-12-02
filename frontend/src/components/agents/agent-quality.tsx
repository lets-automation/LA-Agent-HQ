"use client";

import { ConfirmButton } from "@/components/confirm-button";
import { useState } from "react";
import useSWR from "swr";
import { CheckCircle2, ClipboardCheck, Loader2, Play, Plus, Trash2, XCircle } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { EvalCaseRow, EvalRunRow } from "@/lib/types";

function errText(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

function Score({ run }: { run: EvalRunRow }) {
  if (run.status === "running") return <Loader2 className="size-4 animate-spin text-muted-foreground" aria-label="Running" />;
  if (run.status === "error") return <XCircle className="size-4" style={{ color: "var(--status-critical)" }} aria-label="Error" />;
  const good = run.passed ?? false;
  return (
    <span className="inline-flex items-center gap-1 text-sm tabular-nums" style={{ color: good ? "var(--status-good)" : "var(--status-warning)" }}>
      {good ? <CheckCircle2 className="size-4" /> : <XCircle className="size-4" />}
      {run.score ?? "?"}/10
    </span>
  );
}

/** Agent → Quality: saved test tasks, run read-only and scored by a judge, with history per config version. */
export function AgentQuality({ agentId, canEdit }: { agentId: number; canEdit: boolean }) {
  const { data, mutate, error: dataError } = useSWR<EvalCaseRow[]>(`/api/agents/${agentId}/checks`, {
    refreshInterval: (d) => (d?.some((c) => c.runs.some((r) => r.status === "running")) ? 3000 : 0),
  });
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState({ name: "", prompt: "", criteria: "" });
  const [open, setOpen] = useState<number | null>(null);

  async function act(fn: () => Promise<unknown>, ok?: string) {
    try {
      await fn();
      if (ok) toast.success(ok);
      await mutate();
    } catch (err) {
      toast.error(errText(err, "Something went wrong."));
    }
  }

  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void mutate()} />;

  if (!data) return <Skeleton className="h-40 w-full" />;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          Saved test tasks. A check runs the agent with read-only tools (nothing is sent or saved) and a judge scores the answer. Run them after changing
          instructions or skills.
        </p>
        {canEdit && (
          <div className="flex gap-2">
            {data.length > 0 && (
              <Button size="sm" variant="outline" onClick={() => void act(() => api(`/api/agents/${agentId}/checks/run`, { method: "POST" }), "Running all checks…")}>
                <Play className="size-4" /> Run all
              </Button>
            )}
            <Button size="sm" onClick={() => setAdding(true)}>
              <Plus className="size-4" /> Add check
            </Button>
          </div>
        )}
      </div>

      {data.length === 0 ? (
        <EmptyState icon={ClipboardCheck} title="No quality checks yet" description="Add one here, or press 👍 on a good answer in chat and choose “Save as quality check”." />
      ) : (
        <ul className="space-y-3">
          {data.map((c) => {
            const last = c.runs[0];
            return (
              <li key={c.id} className="rounded-xl border p-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <button type="button" className="min-w-0 text-left" onClick={() => setOpen(open === c.id ? null : c.id)} aria-expanded={open === c.id}>
                    <p className="font-medium">{c.name}</p>
                    <p className="truncate text-xs text-muted-foreground">{c.prompt}</p>
                  </button>
                  <div className="flex items-center gap-2">
                    {last && <Score run={last} />}
                    {canEdit && (
                      <>
                        <Button size="icon-sm" variant="ghost" aria-label={`Run ${c.name}`} disabled={last?.status === "running"} onClick={() => void act(() => api(`/api/checks/${c.id}/run`, { method: "POST" }))}>
                          <Play />
                        </Button>
                        <ConfirmButton size="icon-sm" variant="ghost" aria-label={`Delete ${c.name}`} title={`Delete the check “${c.name}”?`} description="Its past scores go too. This can’t be undone." onConfirm={() => act(() => api(`/api/checks/${c.id}`, { method: "DELETE" }), "Check deleted")}>
                          <Trash2 />
                        </ConfirmButton>
                      </>
                    )}
                  </div>
                </div>
                {c.runs.length > 1 && (
                  <div className="mt-2 flex flex-wrap gap-1.5" aria-label="Score history">
                    {[...c.runs].reverse().map((r) => (
                      <span key={r.id} className="rounded bg-muted px-1.5 py-0.5 text-[11px] tabular-nums" title={`${ago(r.created_at)}${r.agent_version ? ` · config v${r.agent_version}` : ""}`}>
                        {r.agent_version ? `v${r.agent_version}: ` : ""}
                        {r.status === "done" ? `${r.score ?? "?"}` : r.status === "error" ? "err" : "…"}
                      </span>
                    ))}
                  </div>
                )}
                {open === c.id && (
                  <div className="mt-3 space-y-3 border-t pt-3 text-sm">
                    <div>
                      <p className="text-xs font-medium text-muted-foreground">Task</p>
                      <p className="whitespace-pre-wrap">{c.prompt}</p>
                    </div>
                    <div>
                      <p className="text-xs font-medium text-muted-foreground">A good answer…</p>
                      <p className="whitespace-pre-wrap">{c.criteria}</p>
                    </div>
                    {last && last.status !== "running" && (
                      <div>
                        <p className="text-xs font-medium text-muted-foreground">
                          Last answer · {ago(last.created_at)}
                          {last.agent_version ? ` · config v${last.agent_version}` : ""}
                        </p>
                        {last.error ? (
                          <p className="text-destructive">{last.error}</p>
                        ) : (
                          <>
                            <p className="mt-1 text-muted-foreground">Judge: {last.notes}</p>
                            <pre className="mt-1 max-h-64 overflow-auto rounded-lg bg-muted p-3 whitespace-pre-wrap">{last.output}</pre>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <Dialog open={adding} onOpenChange={(o) => !o && setAdding(false)}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>New quality check</DialogTitle>
            <DialogDescription>A typical task, and what a good answer must do.</DialogDescription>
          </DialogHeader>
          <div className="grid gap-3">
            <div>
              <Label htmlFor="ck-name">Name</Label>
              <Input id="ck-name" value={draft.name} placeholder="Price question" onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
            </div>
            <div>
              <Label htmlFor="ck-prompt">Task</Label>
              <Textarea id="ck-prompt" rows={3} value={draft.prompt} placeholder="A jeweller asks how much a WhatsApp ordering bot costs." onChange={(e) => setDraft({ ...draft, prompt: e.target.value })} />
            </div>
            <div>
              <Label htmlFor="ck-criteria">A good answer…</Label>
              <Textarea
                id="ck-criteria"
                rows={3}
                value={draft.criteria}
                placeholder="Uses our real price list (no made-up numbers), asks one question about their order volume, under 120 words."
                onChange={(e) => setDraft({ ...draft, criteria: e.target.value })}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAdding(false)}>
              Cancel
            </Button>
            <Button
              disabled={draft.name.trim().length < 2 || draft.prompt.trim().length < 5 || draft.criteria.trim().length < 5}
              onClick={() =>
                void act(async () => {
                  await api(`/api/agents/${agentId}/checks`, { method: "POST", body: JSON.stringify(draft) });
                  setAdding(false);
                  setDraft({ name: "", prompt: "", criteria: "" });
                }, "Check added")
              }
            >
              Add
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
