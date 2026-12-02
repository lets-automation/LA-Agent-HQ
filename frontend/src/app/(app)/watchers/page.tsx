"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { ConfirmButton } from "@/components/confirm-button";
import { useState } from "react";
import useSWR from "swr";
import { Eye, Pencil, Plus, RefreshCw, Trash2 } from "lucide-react";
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
import { ago } from "@/lib/format";
import type { WatcherRow } from "@/lib/types";

type Draft = Pick<WatcherRow, "name" | "url" | "every_minutes" | "condition" | "keyword" | "action" | "instruction"> & { agent_id: string };
const EMPTY: Draft = { name: "", url: "", every_minutes: 180, condition: "change", keyword: "", action: "alert", agent_id: "", instruction: "" };
const CONDITION = { change: "Anything changes", contains: "A word appears", missing: "A word disappears" } as const;

function errText(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

export default function WatchersPage() {
  usePageTitle("Watchers");
  const me = useMe();
  const isAdmin = me.role === "admin";
  const { data, mutate, error: dataError } = useSWR<WatcherRow[]>("/api/watchers", { refreshInterval: 60_000 });
  const { data: agents } = useAgents();
  const [editing, setEditing] = useState<WatcherRow | "new" | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [checking, setChecking] = useState<number | null>(null);

  function open(w: WatcherRow | "new") {
    setEditing(w);
    setDraft(w === "new" ? EMPTY : { ...w, agent_id: w.agent_id ? String(w.agent_id) : "" });
  }

  async function save() {
    try {
      const body = { ...draft, agent_id: draft.action === "task" && draft.agent_id ? Number(draft.agent_id) : null };
      if (editing === "new") await api("/api/watchers", { method: "POST", body: JSON.stringify(body) });
      else if (editing) await api(`/api/watchers/${editing.id}`, { method: "PATCH", body: JSON.stringify(body) });
      toast.success("Watcher saved");
      setEditing(null);
      await mutate();
    } catch (err) {
      toast.error(errText(err, "Couldn't save the watcher."));
    }
  }

  async function act(fn: () => Promise<unknown>, ok?: string) {
    try {
      await fn();
      if (ok) toast.success(ok);
      await mutate();
    } catch (err) {
      toast.error(errText(err, "Something went wrong."));
    }
  }

  async function check(w: WatcherRow) {
    setChecking(w.id);
    try {
      const r = await api<{ result: { ok: boolean; fired?: boolean; what?: string; error?: string } }>(`/api/watchers/${w.id}/check`, { method: "POST" });
      if (!r.result.ok) toast.error(r.result.error ?? "Couldn't check the page.");
      else toast.success(r.result.fired ? `Changed: ${r.result.what?.slice(0, 120)}` : r.result.what || "No change.");
      await mutate();
    } catch (err) {
      toast.error(errText(err, "Couldn't check."));
    } finally {
      setChecking(null);
    }
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6 p-4 md:p-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Watchers</h1>
          <p className="text-sm text-muted-foreground">Watch public pages or feeds (competitor prices, tenders, news). No AI cost until something changes.</p>
        </div>
        {isAdmin && (
          <Button onClick={() => open("new")}>
            <Plus /> New watcher
          </Button>
        )}
      </div>
      {!data && dataError ? (
        <LoadError error={dataError} onRetry={() => void mutate()} />
        ) : !data ? (
        <Skeleton className="h-40 w-full" />
      ) : data.length === 0 ? (
        <EmptyState icon={Eye} title="Nothing watched yet" description="For example a competitor's pricing page, a government tender RSS feed, or a client's careers page." />
      ) : (
        <ul className="space-y-3">
          {data.map((w) => (
            <li key={w.id} className="rounded-xl border p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="flex items-center gap-2 font-medium">
                    {w.name}
                    {!w.enabled && <Badge variant="secondary">Off</Badge>}
                    {w.last_error && <Badge variant="destructive">Problem</Badge>}
                  </p>
                  <a href={w.url} target="_blank" rel="noopener noreferrer" className="block truncate text-xs text-muted-foreground hover:underline">
                    {w.url}
                  </a>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {CONDITION[w.condition]}
                    {w.keyword ? ` (“${w.keyword}”)` : ""} · every {w.every_minutes} min · {w.action === "task" ? `task for ${w.agent_name ?? "an agent"}` : "alert"} · checked{" "}
                    {ago(w.last_checked_at)}
                    {w.last_changed_at ? ` · last change ${ago(w.last_changed_at)}` : ""} · fired {w.fired}×
                  </p>
                  {w.last_error && <p className="mt-1 text-xs text-destructive">{w.last_error}</p>}
                </div>
                {isAdmin && (
                  <div className="flex items-center gap-1">
                    <Switch checked={w.enabled} aria-label={`${w.name} on/off`} onCheckedChange={(on) => void act(() => api(`/api/watchers/${w.id}`, { method: "PATCH", body: JSON.stringify({ enabled: on }) }))} />
                    <Button variant="ghost" size="icon-sm" aria-label={`Check ${w.name} now`} disabled={checking === w.id} onClick={() => void check(w)}>
                      <RefreshCw className={checking === w.id ? "animate-spin" : undefined} />
                    </Button>
                    <Button variant="ghost" size="icon-sm" aria-label={`Edit ${w.name}`} onClick={() => open(w)}>
                      <Pencil />
                    </Button>
                    <ConfirmButton variant="ghost" size="icon-sm" aria-label={`Delete ${w.name}`} title={`Delete the watcher “${w.name}”?`} onConfirm={() => act(() => api(`/api/watchers/${w.id}`, { method: "DELETE" }), "Watcher deleted")}>
                      <Trash2 />
                    </ConfirmButton>
                  </div>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}

      <Dialog open={editing !== null} onOpenChange={(o) => !o && setEditing(null)}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>{editing === "new" ? "New watcher" : "Edit watcher"}</DialogTitle>
            <DialogDescription>Public pages only. The site&rsquo;s robots.txt is respected. The first check saves a baseline.</DialogDescription>
          </DialogHeader>
          <div className="grid gap-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <Label htmlFor="w-name">Name</Label>
                <Input id="w-name" value={draft.name} placeholder="WATI pricing" onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
              </div>
              <div>
                <Label htmlFor="w-every">Check every (minutes)</Label>
                <Input id="w-every" type="number" min={15} value={draft.every_minutes} onChange={(e) => setDraft({ ...draft, every_minutes: Number(e.target.value) })} />
              </div>
            </div>
            <div>
              <Label htmlFor="w-url">Page or RSS feed</Label>
              <Input id="w-url" value={draft.url} placeholder="https://www.example.com/pricing" onChange={(e) => setDraft({ ...draft, url: e.target.value })} />
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <Label htmlFor="w-cond">Fire when</Label>
                <select id="w-cond" className={`${selectClass} mt-1`} value={draft.condition} onChange={(e) => setDraft({ ...draft, condition: e.target.value as Draft["condition"] })}>
                  {Object.entries(CONDITION).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </div>
              {draft.condition !== "change" && (
                <div>
                  <Label htmlFor="w-kw">Word or phrase</Label>
                  <Input id="w-kw" value={draft.keyword} onChange={(e) => setDraft({ ...draft, keyword: e.target.value })} />
                </div>
              )}
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <Label htmlFor="w-action">Then</Label>
                <select id="w-action" className={`${selectClass} mt-1`} value={draft.action} onChange={(e) => setDraft({ ...draft, action: e.target.value as Draft["action"] })}>
                  <option value="alert">Alert me (bell + Telegram)</option>
                  <option value="task">Give an agent a task</option>
                </select>
              </div>
              {draft.action === "task" && (
                <div>
                  <Label htmlFor="w-agent">Agent</Label>
                  <select id="w-agent" className={`${selectClass} mt-1`} value={draft.agent_id} onChange={(e) => setDraft({ ...draft, agent_id: e.target.value })}>
                    <option value="">Choose…</option>
                    {(agents ?? []).filter((a) => a.status !== "terminated").map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>
            {draft.action === "task" && (
              <div>
                <Label htmlFor="w-instr">What the agent should do</Label>
                <Textarea id="w-instr" rows={2} value={draft.instruction} placeholder="Compare their new prices with ours and suggest a reply." onChange={(e) => setDraft({ ...draft, instruction: e.target.value })} />
              </div>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditing(null)}>
              Cancel
            </Button>
            <Button disabled={draft.name.trim().length < 2 || !draft.url.startsWith("http")} onClick={() => void save()}>
              Save
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
