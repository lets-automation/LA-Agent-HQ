"use client";

import { useState } from "react";
import useSWR, { useSWRConfig } from "swr";
import { toast } from "sonner";
import { selectClass } from "@/components/agents/agent-form";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useAgents } from "@/hooks/use-agents";
import { api, ApiError } from "@/lib/api";
import { PRIORITIES } from "@/lib/tasks";
import type { Goal, TaskPriority } from "@/lib/types";

/** Refresh every cached task/goal list after a change. */
export function useRefreshWork() {
  const { mutate } = useSWRConfig();
  return () => mutate((k) => typeof k === "string" && (k.startsWith("/api/tasks") || k.startsWith("/api/goals")));
}

/** Create a task (optionally assigned: the agent starts working on it right away). */
export function NewTaskDialog({ open, onOpenChange, defaultGoal }: { open: boolean; onOpenChange: (o: boolean) => void; defaultGoal?: number | null }) {
  const { data: agents } = useAgents();
  const { data: goals } = useSWR<Goal[]>(open ? "/api/goals" : null);
  const refresh = useRefreshWork();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [assignee, setAssignee] = useState("");
  const [goal, setGoal] = useState(defaultGoal ? String(defaultGoal) : "");
  const [priority, setPriority] = useState<TaskPriority>("medium");
  const [due, setDue] = useState("");
  const [busy, setBusy] = useState(false);
  // The dialog stays mounted: start each opening from the goal selected on the page (and default priority).
  const [wasOpen, setWasOpen] = useState(open);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      setGoal(defaultGoal ? String(defaultGoal) : "");
      setPriority("medium");
    }
  }

  async function submit() {
    setBusy(true);
    try {
      await api("/api/tasks", {
        method: "POST",
        body: JSON.stringify({
          title,
          description,
          assignee_id: assignee ? Number(assignee) : null,
          goal_id: goal ? Number(goal) : null,
          priority,
          due_at: due ? new Date(`${due}T18:00:00+05:30`).toISOString() : null,
        }),
      });
      toast.success(assignee ? "Task created — the agent is starting on it." : "Task added to the backlog.");
      setTitle("");
      setDescription("");
      setAssignee("");
      setDue("");
      onOpenChange(false);
      await refresh();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't create the task.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>New task</DialogTitle>
          <DialogDescription>Assign it to an agent and it starts right away. Leave it unassigned to park it in the backlog.</DialogDescription>
        </DialogHeader>
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="task-title">Title</Label>
            <Input id="task-title" required value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Find 20 packaging manufacturers in Vapi" />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="task-desc">Details</Label>
            <Textarea
              id="task-desc"
              rows={4}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What should be delivered, and what does good look like?"
            />
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="task-assignee">Assign to</Label>
              <select id="task-assignee" className={selectClass} value={assignee} onChange={(e) => setAssignee(e.target.value)}>
                <option value="">Nobody yet (backlog)</option>
                {(agents ?? [])
                  .filter((a) => a.status === "active")
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.avatar} {a.name}
                    </option>
                  ))}
              </select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="task-goal">Goal / project</Label>
              <select id="task-goal" className={selectClass} value={goal} onChange={(e) => setGoal(e.target.value)}>
                <option value="">None</option>
                {(goals ?? [])
                  .filter((g) => g.status === "active")
                  .map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.kind === "project" ? "↳ " : ""}
                      {g.title}
                    </option>
                  ))}
              </select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="task-priority">Priority</Label>
              <select id="task-priority" className={selectClass} value={priority} onChange={(e) => setPriority(e.target.value as TaskPriority)}>
                {PRIORITIES.map((p) => (
                  <option key={p} value={p} className="capitalize">
                    {p}
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="task-due">Due date</Label>
              <Input id="task-due" type="date" value={due} onChange={(e) => setDue(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy || !title.trim()}>
              Create task
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
