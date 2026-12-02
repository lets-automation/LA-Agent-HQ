"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { ConfirmButton } from "@/components/confirm-button";
import { useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import useSWR from "swr";
import { ArrowLeft, ChevronRight, ExternalLink, MessageSquare, Send, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { selectClass } from "@/components/agents/agent-form";
import { Markdown } from "@/components/chat/markdown";
import { RunList } from "@/components/runs/run-list";
import { DeliverableList } from "@/components/tasks/deliverable-list";
import { useRefreshWork } from "@/components/tasks/new-task-dialog";
import { StatusPill } from "@/components/tasks/pills";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useAgents } from "@/hooks/use-agents";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { ago, usd } from "@/lib/format";
import { PRIORITIES, STATUSES } from "@/lib/tasks";
import type { TaskDetail } from "@/lib/types";
import { cn } from "@/lib/utils";

export default function TaskPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const me = useMe();
  const refreshWork = useRefreshWork();
  const { data: agents } = useAgents();
  const working = (t?: TaskDetail) => t?.run_list.some((r) => r.status === "running" || r.status === "queued");
  const { data: task, error, mutate } = useSWR<TaskDetail>(`/api/tasks/${id}`, { refreshInterval: (t) => (working(t) ? 3000 : 15_000) });
  usePageTitle(task?.title ?? "Task");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);

  async function patch(body: Record<string, unknown>) {
    try {
      await mutate(await api<TaskDetail>(`/api/tasks/${id}`, { method: "PATCH", body: JSON.stringify(body) }), { revalidate: false });
      void refreshWork();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't update the task.");
    }
  }

  async function postComment() {
    if (!comment.trim()) return;
    setBusy(true);
    try {
      await mutate(await api<TaskDetail>(`/api/tasks/${id}/comments`, { method: "POST", body: JSON.stringify({ body: comment }) }), { revalidate: false });
      setComment("");
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't post the comment.");
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    try {
      await api(`/api/tasks/${id}`, { method: "DELETE" });
      await refreshWork();
      router.push("/tasks");
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't delete the task.");
    }
  }

  if (error) return <p className="p-8 text-sm text-muted-foreground">{error instanceof ApiError ? error.message : "Couldn't load this task."}</p>;
  if (!task) {
    return (
      <div className="mx-auto max-w-4xl space-y-4 px-4 py-10 md:px-8">
        <Skeleton className="h-8 w-96" />
        <Skeleton className="h-64 w-full rounded-2xl" />
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-5xl px-4 py-6 md:px-8 md:py-10">
      <Link href="/tasks" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Tasks
      </Link>

      <nav aria-label="Goal chain" className="mt-4 flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
        {task.goal_chain.map((g, i) => (
          <span key={`${g.kind}-${g.id ?? "m"}`} className="inline-flex items-center gap-1">
            {i > 0 && <ChevronRight className="size-3" />}
            <span className="max-w-72 truncate" title={g.title}>
              <span className="capitalize">{g.kind}</span>: {g.title}
            </span>
          </span>
        ))}
      </nav>

      <div className="mt-2 flex flex-wrap items-start gap-3">
        <h1 className="min-w-0 flex-1 text-2xl font-semibold tracking-tight">
          <span className="text-muted-foreground">#{task.id}</span> {task.title}
        </h1>
        {task.conversation_id && (
          <Link href={`/c/${task.conversation_id}`} className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
            <MessageSquare className="size-4" /> From chat
          </Link>
        )}
        {me.role === "admin" && (
          <ConfirmButton variant="ghost" size="icon-sm" aria-label="Delete task" title={`Delete the task “${task.title}”?`} description="Its comments and run history go too. This can’t be undone." onConfirm={remove}>
            <Trash2 />
          </ConfirmButton>
        )}
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-[1fr_16rem]">
        <div className="min-w-0 space-y-6">
          {task.links.length > 0 && (
            <section className="flex flex-wrap gap-2" aria-label="Links">
              {task.links.map((l) => (
                <a
                  key={l.url}
                  href={l.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-sm hover:bg-muted"
                >
                  <ExternalLink className="size-3.5" /> {l.label}
                </a>
              ))}
            </section>
          )}
          {task.description && (
            <section className="rounded-2xl border p-4">
              <Markdown>{task.description}</Markdown>
            </section>
          )}
          {task.result_summary && (
            <section className="rounded-2xl border p-4" style={{ borderColor: "color-mix(in oklab, var(--status-good) 40%, transparent)" }}>
              <h2 className="mb-2 text-sm font-medium">Result</h2>
              <Markdown>{task.result_summary}</Markdown>
            </section>
          )}
          <section>
            <h2 className="mb-2 font-medium">Deliverables</h2>
            <DeliverableList items={task.deliverable_list} />
          </section>
          <section>
            <h2 className="mb-2 font-medium">Discussion</h2>
            <ul className="space-y-3">
              {task.comment_list.map((c) => (
                <li key={c.id} className="flex gap-3">
                  <span className="flex size-8 shrink-0 items-center justify-center rounded-full border bg-card text-sm">{c.avatar ?? "👤"}</span>
                  <div className="min-w-0 flex-1 rounded-2xl bg-muted/50 px-3 py-2">
                    <p className="text-xs text-muted-foreground">
                      <span className="font-medium text-foreground">{c.author}</span> · {ago(c.created_at)}
                    </p>
                    <div className="mt-1 text-sm">
                      <Markdown>{c.body}</Markdown>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
            <form
              className="mt-3 flex items-end gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                void postComment();
              }}
            >
              <Textarea
                rows={2}
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                placeholder={task.assignee_name ? `Comment — ${task.assignee_name} will see it and respond` : "Add a comment"}
                aria-label="Comment"
              />
              <Button type="submit" size="icon" disabled={busy || !comment.trim()} aria-label="Post comment">
                <Send />
              </Button>
            </form>
          </section>
          <section>
            <h2 className="mb-2 font-medium">Runs</h2>
            <RunList runs={task.run_list} />
          </section>
        </div>

        <aside className="space-y-4 text-sm">
          <div className="space-y-1.5">
            <label htmlFor="t-status" className="text-xs text-muted-foreground">
              Status
            </label>
            <div className="flex items-center gap-2">
              <StatusPill status={task.status} />
            </div>
            <select id="t-status" className={selectClass} value={task.status} onChange={(e) => void patch({ status: e.target.value })}>
              {STATUSES.map((s) => (
                <option key={s.key} value={s.key}>
                  {s.label}
                </option>
              ))}
            </select>
          </div>
          <div className="space-y-1.5">
            <label htmlFor="t-assignee" className="text-xs text-muted-foreground">
              Assignee
            </label>
            <select
              id="t-assignee"
              className={selectClass}
              value={task.assignee_id ?? ""}
              onChange={(e) => void patch({ assignee_id: e.target.value ? Number(e.target.value) : null })}
            >
              <option value="">Unassigned</option>
              {(agents ?? []).map((a) => (
                <option key={a.id} value={a.id}>
                  {a.avatar} {a.name}
                </option>
              ))}
            </select>
          </div>
          <div className="space-y-1.5">
            <label htmlFor="t-priority" className="text-xs text-muted-foreground">
              Priority
            </label>
            <select id="t-priority" className={cn(selectClass, "capitalize")} value={task.priority} onChange={(e) => void patch({ priority: e.target.value })}>
              {PRIORITIES.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </div>
          <dl className="space-y-2 rounded-2xl border p-3">
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Requested by</dt>
              <dd>{task.created_by}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Created</dt>
              <dd>{ago(task.created_at)}</dd>
            </div>
            {task.due_at && (
              <div className="flex justify-between">
                <dt className="text-muted-foreground">Due</dt>
                <dd>{new Date(task.due_at).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}</dd>
              </div>
            )}
            <div className="flex justify-between">
              <dt className="text-muted-foreground">AI cost</dt>
              <dd className="tabular-nums">{usd(task.cost_usd)}</dd>
            </div>
          </dl>
        </aside>
      </div>
    </div>
  );
}
