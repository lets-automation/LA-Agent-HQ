"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { useMemo, useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  TouchSensor,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import { FolderKanban, KanbanSquare, List, MessageSquare, Paperclip, Plus, Target } from "lucide-react";
import { toast } from "sonner";
import { selectClass } from "@/components/agents/agent-form";
import { NewTaskDialog, useRefreshWork } from "@/components/tasks/new-task-dialog";
import { PriorityTag, StatusPill } from "@/components/tasks/pills";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { useAgents } from "@/hooks/use-agents";
import { api, ApiError } from "@/lib/api";
import { ago, usd } from "@/lib/format";
import { STATUSES } from "@/lib/tasks";
import type { Goal, TaskRow, TaskStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

function TaskCard({ t }: { t: TaskRow }) {
  const { attributes, listeners, setNodeRef, transform, isDragging } = useDraggable({ id: t.id });
  return (
    <div
      ref={setNodeRef}
      {...attributes}
      {...listeners}
      style={transform ? { transform: `translate3d(${transform.x}px, ${transform.y}px, 0)` } : undefined}
      className={cn("rounded-xl border bg-card p-3 text-sm shadow-xs transition-shadow", isDragging && "relative z-50 shadow-lg ring-2 ring-primary/30")}
    >
      <Link href={`/tasks/${t.id}`} className="font-medium hover:underline" onClick={(e) => isDragging && e.preventDefault()}>
        {t.title}
      </Link>
      {t.goal_title && <p className="mt-1 truncate text-xs text-muted-foreground">↳ {t.goal_title}</p>}
      <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        <span className="truncate">{t.assignee_name ? `${t.assignee_avatar} ${t.assignee_name}` : "Unassigned"}</span>
        <PriorityTag priority={t.priority} />
        {(t.comments ?? 0) > 0 && (
          <span className="inline-flex items-center gap-0.5">
            <MessageSquare className="size-3" /> {t.comments}
          </span>
        )}
        {(t.deliverables ?? 0) > 0 && (
          <span className="inline-flex items-center gap-0.5">
            <Paperclip className="size-3" /> {t.deliverables}
          </span>
        )}
        {t.cost_usd > 0 && <span className="ml-auto tabular-nums">{usd(t.cost_usd)}</span>}
      </div>
    </div>
  );
}

function Column({ status, label, tasks }: { status: TaskStatus; label: string; tasks: TaskRow[] }) {
  const { setNodeRef, isOver } = useDroppable({ id: status });
  return (
    <div ref={setNodeRef} className={cn("flex w-64 shrink-0 flex-col rounded-2xl bg-muted/40 p-2 transition-colors", isOver && "bg-muted")}>
      <div className="flex items-center justify-between px-1.5 pt-1 pb-2">
        <StatusPill status={status} className="border-transparent bg-background" />
        <span className="text-xs text-muted-foreground tabular-nums">{tasks.length}</span>
      </div>
      <div className="flex min-h-24 flex-col gap-2" aria-label={`${label} column`}>
        {tasks.map((t) => (
          <TaskCard key={t.id} t={t} />
        ))}
      </div>
    </div>
  );
}

function GoalTree({ goals, selected, onSelect, onNew }: { goals: Goal[]; selected: number | null; onSelect: (id: number | null) => void; onNew: () => void }) {
  const roots = goals.filter((g) => g.parent_id === null || !goals.some((x) => x.id === g.parent_id));
  const Row = ({ g, depth }: { g: Goal; depth: number }) => (
    <>
      <button
        type="button"
        onClick={() => onSelect(selected === g.id ? null : g.id)}
        className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-muted", selected === g.id && "bg-muted font-medium")}
        style={{ paddingLeft: 8 + depth * 14 }}
      >
        {g.kind === "project" ? <FolderKanban className="size-3.5 shrink-0" /> : <Target className="size-3.5 shrink-0" />}
        <span className={cn("min-w-0 flex-1 truncate", g.status !== "active" && "text-muted-foreground line-through")}>{g.title}</span>
        <span className="text-xs text-muted-foreground tabular-nums">
          {g.done_tasks}/{g.open_tasks + g.done_tasks}
        </span>
      </button>
      {goals
        .filter((c) => c.parent_id === g.id)
        .map((c) => (
          <Row key={c.id} g={c} depth={depth + 1} />
        ))}
    </>
  );
  return (
    <div className="rounded-2xl border p-2">
      <div className="flex items-center justify-between px-2 py-1">
        <p className="text-xs font-medium text-muted-foreground">Goals &amp; projects</p>
        <Button variant="ghost" size="icon-sm" aria-label="New goal" onClick={onNew}>
          <Plus />
        </Button>
      </div>
      {goals.length === 0 ? (
        <p className="px-2 py-3 text-xs text-muted-foreground">No goals yet. The Chief creates them when it plans work.</p>
      ) : (
        roots.map((g) => <Row key={g.id} g={g} depth={0} />)
      )}
    </div>
  );
}

function NewGoalDialog({ open, onOpenChange, goals }: { open: boolean; onOpenChange: (o: boolean) => void; goals: Goal[] }) {
  const refresh = useRefreshWork();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [parent, setParent] = useState("");
  async function submit() {
    try {
      await api("/api/goals", {
        method: "POST",
        body: JSON.stringify({ title, description, kind: parent ? "project" : "goal", parent_id: parent ? Number(parent) : null }),
      });
      setTitle("");
      setDescription("");
      onOpenChange(false);
      await refresh();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't create the goal.");
    }
  }
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New goal or project</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="goal-title">Title</Label>
            <Input id="goal-title" required value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Win 5 textile clients this quarter" />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="goal-parent">Part of</Label>
            <select id="goal-parent" className={selectClass} value={parent} onChange={(e) => setParent(e.target.value)}>
              <option value="">Company mission (a goal)</option>
              {goals
                .filter((g) => g.kind === "goal")
                .map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.title} (a project under it)
                  </option>
                ))}
            </select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="goal-desc">Description</Label>
            <Textarea id="goal-desc" rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={!title.trim()}>
              Create
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export default function TasksPage() {
  usePageTitle("Tasks");
  const [view, setView] = useState<"board" | "list">("board");
  const [goal, setGoal] = useState<number | null>(null);
  const [assignee, setAssignee] = useState("");
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);
  const [creatingGoal, setCreatingGoal] = useState(false);
  const { data: agents } = useAgents();
  const { data: goals } = useSWR<Goal[]>("/api/goals");
  const { data: tasks, error, mutate } = useSWR<TaskRow[]>("/api/tasks", { refreshInterval: 10_000 });
  // Touch: press-and-hold to drag, so a normal swipe still scrolls the board on a phone.
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 200, tolerance: 5 } }),
    useSensor(KeyboardSensor),
  );

  const filtered = useMemo(
    () =>
      (tasks ?? []).filter(
        (t) =>
          (goal === null || t.goal_id === goal) &&
          (!assignee || String(t.assignee_id) === assignee) &&
          (!query || t.title.toLowerCase().includes(query.toLowerCase())),
      ),
    [tasks, goal, assignee, query],
  );

  async function onDragEnd(e: DragEndEvent) {
    const status = e.over?.id as TaskStatus | undefined;
    const task = tasks?.find((t) => t.id === e.active.id);
    if (!status || !task || task.status === status) return;
    const optimistic = tasks!.map((t) => (t.id === task.id ? { ...t, status } : t));
    try {
      await mutate(
        async () => {
          await api(`/api/tasks/${task.id}`, { method: "PATCH", body: JSON.stringify({ status }) });
          return optimistic;
        },
        { optimisticData: optimistic, rollbackOnError: true, revalidate: true },
      );
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't move the task.");
    }
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-3 px-4 pt-6 md:px-8 md:pt-10">
        <h1 className="mr-auto text-2xl font-semibold tracking-tight">Tasks</h1>
        <div className="inline-flex rounded-lg border p-0.5">
          <Button variant={view === "board" ? "secondary" : "ghost"} size="sm" onClick={() => setView("board")} aria-pressed={view === "board"}>
            <KanbanSquare /> Board
          </Button>
          <Button variant={view === "list" ? "secondary" : "ghost"} size="sm" onClick={() => setView("list")} aria-pressed={view === "list"}>
            <List /> List
          </Button>
        </div>
        <Button onClick={() => setCreating(true)}>
          <Plus /> New task
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-2 px-4 pt-4 md:px-8">
        <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search tasks…" className="h-8 w-56" aria-label="Search tasks" />
        <select className={cn(selectClass, "h-8 w-48")} value={assignee} onChange={(e) => setAssignee(e.target.value)} aria-label="Filter by agent">
          <option value="">All agents</option>
          {(agents ?? []).map((a) => (
            <option key={a.id} value={a.id}>
              {a.avatar} {a.name}
            </option>
          ))}
        </select>
        {/* Phones/tablets: the goal tree is hidden, so goals are a simple picker here. */}
        <select
          className={cn(selectClass, "w-auto lg:hidden")}
          value={goal ?? ""}
          aria-label="Filter by goal"
          onChange={(e) => setGoal(e.target.value ? Number(e.target.value) : null)}
        >
          <option value="">All goals</option>
          {(goals ?? []).map((g) => (
            <option key={g.id} value={g.id}>
              {g.kind === "project" ? "↳ " : ""}
              {g.title}
            </option>
          ))}
        </select>
        <Button variant="outline" size="sm" className="lg:hidden" onClick={() => setCreatingGoal(true)}>
          New goal
        </Button>
        {goal !== null && (
          <Button variant="outline" size="sm" className="hidden lg:inline-flex" onClick={() => setGoal(null)}>
            Goal: {goals?.find((g) => g.id === goal)?.title} ✕
          </Button>
        )}
      </div>

      {error && <p className="px-8 pt-4 text-sm text-destructive">{error instanceof ApiError ? error.message : "Couldn't load tasks."}</p>}

      <div className="flex min-h-0 flex-1 gap-4 p-4 md:px-8">
        <aside className="hidden w-64 shrink-0 lg:block">
          <GoalTree goals={goals ?? []} selected={goal} onSelect={setGoal} onNew={() => setCreatingGoal(true)} />
        </aside>
        <div className="min-w-0 flex-1">
          {!tasks ? (
            <div className="flex gap-3">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="h-72 w-72 rounded-2xl" />
              ))}
            </div>
          ) : view === "board" ? (
            <DndContext sensors={sensors} onDragEnd={(e) => void onDragEnd(e)}>
              <div className="flex h-full gap-3 overflow-x-auto pb-4">
                {STATUSES.map((s) => (
                  <Column key={s.key} status={s.key} label={s.label} tasks={filtered.filter((t) => t.status === s.key)} />
                ))}
              </div>
            </DndContext>
          ) : filtered.length === 0 ? (
            <p className="py-10 text-center text-sm text-muted-foreground">No tasks match.</p>
          ) : (
            <div className="overflow-x-auto rounded-2xl border">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Task</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Assignee</TableHead>
                    <TableHead>Priority</TableHead>
                    <TableHead>Updated</TableHead>
                    <TableHead className="text-right">Cost</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filtered.map((t) => (
                    <TableRow key={t.id}>
                      <TableCell className="max-w-80">
                        <Link href={`/tasks/${t.id}`} className="font-medium hover:underline">
                          {t.title}
                        </Link>
                        {t.goal_title && <p className="truncate text-xs text-muted-foreground">↳ {t.goal_title}</p>}
                      </TableCell>
                      <TableCell>
                        <StatusPill status={t.status} />
                      </TableCell>
                      <TableCell className="whitespace-nowrap">{t.assignee_name ? `${t.assignee_avatar} ${t.assignee_name}` : "—"}</TableCell>
                      <TableCell>
                        <PriorityTag priority={t.priority} />
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-muted-foreground">{ago(t.updated_at)}</TableCell>
                      <TableCell className="text-right tabular-nums">{usd(t.cost_usd)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </div>
      </div>

      <NewTaskDialog open={creating} onOpenChange={setCreating} defaultGoal={goal} />
      <NewGoalDialog open={creatingGoal} onOpenChange={setCreatingGoal} goals={goals ?? []} />
    </div>
  );
}
