"use client";

import { useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import useSWR from "swr";
import { ArrowLeft, Inbox, ListTodo, MessageSquarePlus, Pause, Pencil, Play, UserMinus, Zap, type LucideIcon } from "lucide-react";
import { toast } from "sonner";
import { AgentForm } from "@/components/agents/agent-form";
import { AgentStatusBadge } from "@/components/agents/agent-status";
import { Meter } from "@/components/budget/meter";
import { MemoryNotes } from "@/components/knowledge/memory-notes";
import { RunList } from "@/components/runs/run-list";
import { StatusPill } from "@/components/tasks/pills";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { useAgents, useToolCatalog } from "@/hooks/use-agents";
import { useChats } from "@/hooks/use-chats";
import { AgentHistory } from "@/components/agents/agent-history";
import { AgentQuality } from "@/components/agents/agent-quality";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { describeCron } from "@/lib/cron";
import { ago, usd } from "@/lib/format";
import type { Agent, AgentSpec, Conversation, RunRow, TaskRow } from "@/lib/types";

function Soon({ icon: Icon, text }: { icon: LucideIcon; text: string }) {
  return (
    <div className="flex flex-col items-center rounded-2xl border border-dashed px-6 py-12 text-center">
      <Icon className="size-6 text-muted-foreground" />
      <p className="mt-3 max-w-sm text-sm text-muted-foreground">{text}</p>
    </div>
  );
}

type InboxRow = { id: number; kind: string; body: string; ref_id: number | null; read: boolean; created_at: string | null };

function AgentInbox({ agentId }: { agentId: number }) {
  const { data: items } = useSWR<InboxRow[]>(`/api/agents/${agentId}/inbox`, { refreshInterval: 15_000 });
  if (!items) return <Skeleton className="h-20 w-full rounded-xl" />;
  if (items.length === 0) return <p className="text-sm text-muted-foreground">Inbox is empty.</p>;
  return (
    <ul className="max-h-72 space-y-2 overflow-y-auto">
      {items.slice(0, 20).map((i) => (
        <li key={i.id} className="flex items-start gap-2 text-sm">
          <span
            className="mt-1.5 size-2 shrink-0 rounded-full"
            style={{ background: i.read ? "var(--border)" : "var(--chart-series)" }}
            aria-label={i.read ? "Read" : "Unread"}
          />
          <span className="min-w-0 flex-1">
            <span className="text-xs text-muted-foreground">
              {i.kind.replaceAll("_", " ")} · {ago(i.created_at)}
            </span>
            <span className="block break-words">{i.body}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

function AgentTasks({ agentId }: { agentId: number }) {
  const { data: tasks } = useSWR<TaskRow[]>(`/api/tasks?assignee_id=${agentId}`, { refreshInterval: 15_000 });
  if (!tasks) return <Skeleton className="h-32 w-full rounded-xl" />;
  if (tasks.length === 0) return <Soon icon={ListTodo} text="No tasks assigned yet." />;
  return (
    <ul className="divide-y rounded-xl border">
      {tasks.map((t) => (
        <li key={t.id}>
          <Link href={`/tasks/${t.id}`} className="flex items-center gap-3 p-3 text-sm hover:bg-muted/40">
            <span className="min-w-0 flex-1 truncate font-medium">{t.title}</span>
            <span className="hidden text-xs text-muted-foreground sm:inline">{ago(t.updated_at)}</span>
            <StatusPill status={t.status} />
          </Link>
        </li>
      ))}
    </ul>
  );
}

export default function AgentProfilePage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const me = useMe();
  const isAdmin = me.role === "admin";
  const { data: agent, error, mutate } = useSWR<Agent>(`/api/agents/${id}`);
  const { mutate: refreshList } = useAgents();
  const { data: catalog } = useToolCatalog();
  const { data: chats, mutate: refreshChats } = useChats();
  const { data: runs } = useSWR<RunRow[]>(`/api/runs?agent_id=${id}&limit=50`, { refreshInterval: 10_000 });
  const [editing, setEditing] = useState(false);
  const [retiring, setRetiring] = useState(false);
  const [prompt, setPrompt] = useState<string | null>(null);
  const [tools, setTools] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);

  async function patch(body: Partial<AgentSpec> & { status?: string }, success: string) {
    setBusy(true);
    try {
      await mutate(await api<Agent>(`/api/agents/${id}`, { method: "PATCH", body: JSON.stringify(body) }), { revalidate: false });
      void refreshList();
      toast.success(success);
      return true;
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't save.");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function startChat() {
    try {
      const conv = await api<Conversation>("/api/conversations", { method: "POST", body: JSON.stringify({ agent_id: Number(id) }) });
      await refreshChats();
      router.push(`/c/${conv.id}`);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't start a chat.");
    }
  }

  if (error) {
    return <p className="p-8 text-sm text-muted-foreground">{error instanceof ApiError ? error.message : "Couldn't load this agent."}</p>;
  }
  if (!agent) {
    return (
      <div className="mx-auto max-w-5xl space-y-4 px-4 py-10 md:px-8">
        <Skeleton className="h-16 w-80" />
        <Skeleton className="h-72 w-full rounded-2xl" />
      </div>
    );
  }

  const agentChats = (chats ?? []).filter((c) => c.agent_id === agent.id);
  const promptValue = prompt ?? agent.system_prompt ?? "";
  const toolValue = tools ?? agent.tools;

  return (
    <div className="mx-auto w-full max-w-5xl px-4 py-6 md:px-8 md:py-10">
      <Link href="/agents" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Agents
      </Link>

      <div className="mt-4 flex flex-wrap items-start gap-4">
        <div className="flex size-14 items-center justify-center rounded-2xl bg-muted text-3xl" aria-hidden>
          {agent.avatar}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-semibold tracking-tight">{agent.name}</h1>
            <AgentStatusBadge agent={agent} />
          </div>
          <p className="text-muted-foreground">{agent.title}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => void startChat()}>
            <MessageSquarePlus /> Chat
          </Button>
          {isAdmin && agent.status === "active" && (
            <Button
              variant="outline"
              onClick={async () => {
                try {
                  const r = await api<{ queued: boolean }>(`/api/agents/${agent.id}/run`, { method: "POST" });
                  toast.success(r.queued ? `${agent.name} is checking its inbox and tasks now.` : `${agent.name} already has a run queued.`);
                } catch (err) {
                  toast.error(err instanceof ApiError ? err.message : "Couldn't wake the agent.");
                }
              }}
            >
              <Zap /> Run now
            </Button>
          )}
          {isAdmin && agent.status !== "terminated" && (
            <>
              {agent.status === "paused" ? (
                <Button variant="outline" disabled={busy} onClick={() => void patch({ status: "active" }, `${agent.name} resumed.`)}>
                  <Play /> Resume
                </Button>
              ) : (
                <Button variant="outline" disabled={busy} onClick={() => void patch({ status: "paused" }, `${agent.name} paused.`)}>
                  <Pause /> Pause
                </Button>
              )}
              <Button variant="outline" onClick={() => setEditing(true)}>
                <Pencil /> Edit
              </Button>
              {!agent.is_chief && (
                <Button variant="ghost" onClick={() => setRetiring(true)}>
                  <UserMinus /> Retire
                </Button>
              )}
            </>
          )}
        </div>
      </div>

      <Tabs defaultValue="overview" className="mt-6">
        <TabsList className="w-full justify-start overflow-x-auto">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="instructions">Instructions</TabsTrigger>
          <TabsTrigger value="tools">Tools</TabsTrigger>
          <TabsTrigger value="memory">Memory</TabsTrigger>
          <TabsTrigger value="tasks">Tasks</TabsTrigger>
          <TabsTrigger value="runs">Runs</TabsTrigger>
          <TabsTrigger value="quality">Quality</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
          <TabsTrigger value="chat">Chat</TabsTrigger>
        </TabsList>

        <TabsContent value="overview" className="mt-4 space-y-4">
          <section className="rounded-2xl border p-5">
            <p className="text-sm">{agent.role_description}</p>
            <dl className="mt-4 grid gap-4 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-xs text-muted-foreground">Reports to</dt>
                <dd>{agent.manager_name ?? "The Board"}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Model</dt>
                <dd className="font-mono text-xs">{agent.model}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Heartbeat</dt>
                <dd>{describeCron(agent.heartbeat_cron)}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Last run</dt>
                <dd>{ago(agent.last_run_at)}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Created by</dt>
                <dd>{agent.created_by === "seed" ? "Starter company" : agent.created_by.startsWith("agent") ? "Hired by an agent" : "The Board"}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Direct reports</dt>
                <dd>{agent.reports.length}</dd>
              </div>
            </dl>
            <div className="mt-5 max-w-md space-y-1.5">
              <div className="flex justify-between text-xs">
                <span className="text-muted-foreground">Budget this month</span>
                <span className="tabular-nums">
                  {usd(agent.spent_usd)} / {usd(agent.monthly_budget_usd, 0)}
                </span>
              </div>
              <Meter spent={agent.spent_usd} limit={agent.monthly_budget_usd} />
            </div>
          </section>
          <section className="rounded-2xl border p-5">
            <h2 className="flex items-center gap-2 font-medium">
              <Inbox className="size-4" /> Inbox
              {(agent.unread_inbox ?? 0) > 0 && <span className="text-xs font-normal text-muted-foreground">{agent.unread_inbox} unread</span>}
            </h2>
            <div className="mt-3">
              <AgentInbox agentId={agent.id} />
            </div>
          </section>
          <section className="rounded-2xl border p-5">
            <h2 className="font-medium">Scheduled duties</h2>
            {agent.duties.length === 0 ? (
              <p className="mt-2 text-sm text-muted-foreground">No scheduled duties — this agent works when tasks or messages arrive.</p>
            ) : (
              <ul className="mt-3 space-y-3">
                {agent.duties.map((d) => (
                  <li key={d.name} className="text-sm">
                    <p className="font-medium">
                      {d.name} <span className="font-normal text-muted-foreground">· {describeCron(d.cron)}</span>
                    </p>
                    <p className="text-muted-foreground">{d.instruction}</p>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </TabsContent>

        <TabsContent value="instructions" className="mt-4">
          <Textarea
            value={promptValue}
            onChange={(e) => setPrompt(e.target.value)}
            readOnly={!isAdmin}
            rows={18}
            className="font-mono text-xs leading-relaxed"
            aria-label="Instructions"
          />
          {isAdmin && (
            <div className="mt-3 flex justify-end gap-2">
              <Button variant="outline" disabled={prompt === null} onClick={() => setPrompt(null)}>
                Discard
              </Button>
              <Button
                disabled={busy || prompt === null || promptValue.trim().length < 20}
                onClick={() => void patch({ system_prompt: promptValue }, "Instructions saved.").then((ok) => ok && setPrompt(null))}
              >
                Save instructions
              </Button>
            </div>
          )}
        </TabsContent>

        <TabsContent value="tools" className="mt-4">
          <div className="divide-y rounded-2xl border">
            {(catalog ?? []).map((t) => (
              <label key={t.name} className="flex cursor-pointer items-start gap-3 p-3 text-sm hover:bg-muted/40">
                <input
                  type="checkbox"
                  className="mt-1"
                  disabled={!isAdmin}
                  checked={toolValue.includes(t.name)}
                  onChange={(e) => setTools(e.target.checked ? [...toolValue, t.name] : toolValue.filter((x) => x !== t.name))}
                />
                <span className="min-w-0 flex-1">
                  <span className="font-mono text-xs font-medium">{t.name}</span>
                  <span className="ml-2 rounded-full border px-1.5 py-0.5 text-[10px] text-muted-foreground">
                    {t.side_effect === "external" ? "needs approval" : t.side_effect === "write" ? "internal write" : "read-only"}
                  </span>
                  <span className="mt-0.5 block text-muted-foreground">{t.description}</span>
                </span>
              </label>
            ))}
          </div>
          {isAdmin && (
            <div className="mt-3 flex justify-end gap-2">
              <Button variant="outline" disabled={tools === null} onClick={() => setTools(null)}>
                Discard
              </Button>
              <Button disabled={busy || tools === null} onClick={() => void patch({ tools: toolValue }, "Tools saved.").then((ok) => ok && setTools(null))}>
                Save tools
              </Button>
            </div>
          )}
        </TabsContent>

        <TabsContent value="memory" className="mt-4">
          <MemoryNotes
            agentId={agent.id}
            emptyText={`No notes yet. ${agent.name} saves facts and preferences here, and gets a short "lessons learned" note after each finished task.`}
          />
        </TabsContent>
        <TabsContent value="tasks" className="mt-4">
          <AgentTasks agentId={agent.id} />
        </TabsContent>
        <TabsContent value="runs" className="mt-4">
          <RunList runs={runs} />
        </TabsContent>
        <TabsContent value="quality" className="mt-4">
          <AgentQuality agentId={agent.id} canEdit={isAdmin} />
        </TabsContent>
        <TabsContent value="history" className="mt-4">
          <AgentHistory agentId={agent.id} canRestore={isAdmin} onRestored={() => void Promise.all([mutate(), refreshList()])} />
        </TabsContent>

        <TabsContent value="chat" className="mt-4 space-y-3">
          <Button onClick={() => void startChat()}>
            <MessageSquarePlus /> New chat with {agent.name}
          </Button>
          {agentChats.length > 0 && (
            <ul className="divide-y rounded-2xl border">
              {agentChats.map((c) => (
                <li key={c.id}>
                  <Link href={`/c/${c.id}`} className="flex items-center justify-between p-3 text-sm hover:bg-muted/40">
                    <span className="truncate">{c.title}</span>
                    <span className="text-xs text-muted-foreground">{ago(c.updated_at)}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </TabsContent>
      </Tabs>

      <Dialog open={editing} onOpenChange={setEditing}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Edit {agent.name}</DialogTitle>
          </DialogHeader>
          {editing && (
            <AgentForm
              initial={{
                name: agent.name,
                title: agent.title,
                role_description: agent.role_description,
                system_prompt: agent.system_prompt ?? "",
                model: agent.model,
                tools: agent.tools,
                heartbeat_cron: agent.heartbeat_cron,
                monthly_budget_usd: agent.monthly_budget_usd,
                manager_id: agent.manager_id,
                avatar: agent.avatar,
              }}
              selfId={agent.id}
              submitLabel="Save changes"
              busy={busy}
              onCancel={() => setEditing(false)}
              onSubmit={(spec) => void patch(spec, "Saved.").then((ok) => ok && setEditing(false))}
            />
          )}
        </DialogContent>
      </Dialog>

      <AlertDialog open={retiring} onOpenChange={setRetiring}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Retire {agent.name}?</AlertDialogTitle>
            <AlertDialogDescription>
              It stops working immediately and leaves the org chart. Its reports move up to {agent.manager_name ?? "the Board"}. History and costs are kept.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() =>
                void patch({ status: "terminated" }, `${agent.name} retired.`).then((ok) => {
                  if (ok) router.push("/agents");
                })
              }
            >
              Retire
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
