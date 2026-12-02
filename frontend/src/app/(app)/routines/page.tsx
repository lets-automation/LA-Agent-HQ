"use client";

import { CronPicker } from "@/components/cron-picker";
import { usePageTitle } from "@/hooks/use-page-title";
import { ConfirmButton } from "@/components/confirm-button";
import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { Copy, Pencil, Play, Plus, Repeat, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { selectClass } from "@/components/agents/agent-form";
import { EmptyState } from "@/components/empty-state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { useAgents } from "@/hooks/use-agents";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { describeCron } from "@/lib/cron";
import { ago } from "@/lib/format";
import type { RoutineRow, RoutineRun } from "@/lib/types";

type Draft = { name: string; instruction: string; agent_id: string; cron: string; webhook: boolean; skip_if_open: boolean; priority: RoutineRow["priority"] };

const EMPTY: Draft = { name: "", instruction: "", agent_id: "", cron: "0 10 * * 1", webhook: false, skip_if_open: true, priority: "medium" };

const PRESETS = [
  { label: "Every weekday 10:00", cron: "0 10 * * 1-5" },
  { label: "Every Monday 09:00", cron: "0 9 * * 1" },
  { label: "1st of the month 09:00", cron: "0 9 1 * *" },
  { label: "Only by trigger / Run now", cron: "" },
];

function errText(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

function Runs({ routine }: { routine: RoutineRow }) {
  const { data, error: dataError, mutate: dataReload } = useSWR<RoutineRun[]>(`/api/routines/${routine.id}/runs`);
  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void dataReload()} />;
  if (!data) return <Skeleton className="h-16 w-full" />;
  if (!data.length) return <p className="text-sm text-muted-foreground">No runs yet.</p>;
  return (
    <ul className="divide-y text-sm">
      {data.slice(0, 10).map((t) => (
        <li key={t.id} className="flex items-center justify-between gap-3 py-1.5">
          <Link href={`/tasks/${t.id}`} className="min-w-0 truncate hover:underline">
            {t.title}
          </Link>
          <span className="shrink-0 text-xs text-muted-foreground">
            {t.status.replace("_", " ")} · {ago(t.created_at)}
          </span>
        </li>
      ))}
    </ul>
  );
}

export default function RoutinesPage() {
  usePageTitle("Routines");
  const me = useMe();
  const isAdmin = me.role === "admin";
  const { data, mutate, error: dataError } = useSWR<RoutineRow[]>("/api/routines", { refreshInterval: 30_000 });
  const { data: agents } = useAgents();
  const [editing, setEditing] = useState<RoutineRow | "new" | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [open, setOpen] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);

  function edit(r: RoutineRow | "new") {
    setEditing(r);
    setDraft(
      r === "new"
        ? { ...EMPTY, agent_id: String(agents?.find((a) => !a.is_chief && a.status === "active")?.id ?? "") }
        : { name: r.name, instruction: r.instruction, agent_id: String(r.agent_id ?? ""), cron: r.cron ?? "", webhook: r.webhook,
            skip_if_open: r.skip_if_open, priority: r.priority },
    );
  }

  async function save() {
    setSaving(true);
    try {
      const body = { ...draft, agent_id: Number(draft.agent_id), cron: draft.cron.trim() || null };
      if (editing === "new") await api("/api/routines", { method: "POST", body: JSON.stringify(body) });
      else if (editing) await api(`/api/routines/${editing.id}`, { method: "PATCH", body: JSON.stringify(body) });
      toast.success("Routine saved");
      setEditing(null);
      await mutate();
    } catch (err) {
      toast.error(errText(err, "Couldn't save the routine."));
    } finally {
      setSaving(false);
    }
  }

  async function act(fn: () => Promise<unknown>, ok: string) {
    try {
      await fn();
      toast.success(ok);
      await mutate();
    } catch (err) {
      toast.error(errText(err, "Something went wrong."));
    }
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6 p-4 md:p-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Routines</h1>
          <p className="text-sm text-muted-foreground">Recurring or triggered work. Every run becomes a task you can follow on the board.</p>
        </div>
        {isAdmin && (
          <Button onClick={() => edit("new")}>
            <Plus /> New routine
          </Button>
        )}
      </div>

      {!data && dataError ? (
        <LoadError error={dataError} onRetry={() => void mutate()} />
        ) : !data ? (
        <Skeleton className="h-40 w-full" />
      ) : data.length === 0 ? (
        <EmptyState
          icon={Repeat}
          title="No routines yet"
          description="For example: every Monday the Lead Hunter finds 10 new jewellers in Surat, or a form on your website triggers a proposal draft."
        />
      ) : (
        <ul className="space-y-3">
          {data.map((r) => (
            <li key={r.id} className="rounded-xl border p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <button type="button" className="min-w-0 text-left" onClick={() => setOpen(open === r.id ? null : r.id)} aria-expanded={open === r.id}>
                  <p className="flex items-center gap-2 font-medium">
                    {r.name}
                    {!r.enabled && <Badge variant="secondary">Off</Badge>}
                    {r.webhook && <Badge variant="outline">Webhook</Badge>}
                  </p>
                  <p className="text-sm text-muted-foreground">
                    {r.agent_name ?? "No agent"} · {r.cron ? describeCron(r.cron) : "Trigger / Run now only"} · {r.runs} run{r.runs === 1 ? "" : "s"}
                    {r.last_fired_at ? ` · last ${ago(r.last_fired_at)}${r.last_status ? ` (${r.last_status.replace("_", " ")})` : ""}` : ""}
                  </p>
                </button>
                {isAdmin && (
                  <div className="flex items-center gap-1">
                    <Switch
                      checked={r.enabled}
                      aria-label={`${r.name} on/off`}
                      onCheckedChange={(on) => void act(() => api(`/api/routines/${r.id}`, { method: "PATCH", body: JSON.stringify({ enabled: on }) }), on ? "Turned on" : "Turned off")}
                    />
                    <Button variant="ghost" size="icon-sm" aria-label={`Run ${r.name} now`} onClick={() => void act(() => api(`/api/routines/${r.id}/run`, { method: "POST" }), "Started: a task was created")}>
                      <Play />
                    </Button>
                    <Button variant="ghost" size="icon-sm" aria-label={`Edit ${r.name}`} onClick={() => edit(r)}>
                      <Pencil />
                    </Button>
                    <ConfirmButton variant="ghost" size="icon-sm" aria-label={`Delete ${r.name}`} title={`Delete the routine “${r.name}”?`} description="Its trigger link stops working for any form or Zapier that calls it. This can’t be undone." onConfirm={() => act(() => api(`/api/routines/${r.id}`, { method: "DELETE" }), "Routine deleted")}>
                      <Trash2 />
                    </ConfirmButton>
                  </div>
                )}
              </div>
              {open === r.id && (
                <div className="mt-3 space-y-3 border-t pt-3">
                  <p className="text-sm whitespace-pre-wrap">{r.instruction}</p>
                  {r.webhook_path && isAdmin && (
                    <div className="flex items-center gap-2 text-xs">
                      <code className="min-w-0 truncate rounded bg-muted px-2 py-1">POST {window.location.origin + r.webhook_path}</code>
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        aria-label="Copy trigger URL"
                        onClick={() => void navigator.clipboard.writeText(window.location.origin + r.webhook_path).then(() => toast.success("Copied"))}
                      >
                        <Copy />
                      </Button>
                    </div>
                  )}
                  <div>
                    <p className="mb-1 text-xs font-medium text-muted-foreground">Recent runs</p>
                    <Runs routine={r} />
                  </div>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      <Dialog open={editing !== null} onOpenChange={(o) => !o && setEditing(null)}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>{editing === "new" ? "New routine" : "Edit routine"}</DialogTitle>
            <DialogDescription>Each run creates a task for the agent, with this instruction.</DialogDescription>
          </DialogHeader>
          <form
            className="grid gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              void save();
            }}
          >
            <div>
              <Label htmlFor="r-name">Name</Label>
              <Input id="r-name" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="Weekly lead scan" />
            </div>
            <div>
              <Label htmlFor="r-agent">Agent</Label>
              <select id="r-agent" className={`${selectClass} mt-1`} value={draft.agent_id} onChange={(e) => setDraft({ ...draft, agent_id: e.target.value })}>
                <option value="">Choose…</option>
                {(agents ?? [])
                  .filter((a) => a.status !== "terminated")
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name}
                    </option>
                  ))}
              </select>
            </div>
            <div>
              <Label htmlFor="r-instruction">Instruction</Label>
              <Textarea
                id="r-instruction"
                rows={4}
                value={draft.instruction}
                onChange={(e) => setDraft({ ...draft, instruction: e.target.value })}
                placeholder="Find 10 new diamond and jewellery businesses in Surat with a public phone number, score them and save them as leads."
              />
            </div>
            <CronPicker
              id="r-cron"
              label="When does it run?"
              value={draft.cron}
              onChange={(cron) => setDraft({ ...draft, cron })}
              presets={PRESETS}
              emptyText="No schedule: runs only from the trigger URL or Run now."
            />
            <label className="flex items-center justify-between gap-3 text-sm">
              <span>
                Trigger URL
                <span className="block text-xs text-muted-foreground">A secret link that starts a run (e.g. from a website form or Zapier); its JSON is passed along.</span>
              </span>
              <Switch checked={draft.webhook} onCheckedChange={(v) => setDraft({ ...draft, webhook: v })} aria-label="Trigger URL" />
            </label>
            <label className="flex items-center justify-between gap-3 text-sm">
              <span>
                Skip while the last run is still open
                <span className="block text-xs text-muted-foreground">Stops runs from piling up if the agent hasn&rsquo;t finished.</span>
              </span>
              <Switch checked={draft.skip_if_open} onCheckedChange={(v) => setDraft({ ...draft, skip_if_open: v })} aria-label="Skip while open" />
            </label>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setEditing(null)}>
                Cancel
              </Button>
              <Button type="submit" disabled={saving || draft.name.trim().length < 2 || draft.instruction.trim().length < 5 || !draft.agent_id}>
                Save
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
