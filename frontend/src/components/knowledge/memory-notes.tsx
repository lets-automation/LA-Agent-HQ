"use client";

import { ConfirmButton } from "@/components/confirm-button";
import { useState } from "react";
import useSWR from "swr";
import { Bot, GraduationCap, MessageSquareWarning, NotebookPen, Pencil, Plus, Trash2, User, type LucideIcon } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";

export type MemoryNote = {
  id: number;
  scope: "company" | "agent";
  agent_id: number | null;
  key: string;
  content: string;
  source: "human" | "agent" | "lesson" | "feedback" | string;
  task_id: number | null;
  updated_at: string | null;
};

const SOURCE: Record<string, { icon: LucideIcon; label: string }> = {
  human: { icon: User, label: "Board" },
  agent: { icon: Bot, label: "Agent" },
  lesson: { icon: GraduationCap, label: "Lesson learned" },
  feedback: { icon: MessageSquareWarning, label: "From your feedback" },
};
// Any future source still renders instead of crashing the page.
const OTHER = { icon: NotebookPen, label: "Note" };

/** Editable list of memory notes: company-wide (`agentId` omitted) or one agent's. */
export function MemoryNotes({ agentId, emptyText }: { agentId?: number; emptyText: string }) {
  const me = useMe();
  const isAdmin = me.role === "admin";
  const key = agentId ? `/api/memory?scope=agent&agent_id=${agentId}` : "/api/memory?scope=company";
  const { data: notes, mutate, error: notesError } = useSWR<MemoryNote[]>(key);
  const [editing, setEditing] = useState<MemoryNote | "new" | null>(null);
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");

  function open(note: MemoryNote | "new") {
    setTitle(note === "new" ? "" : note.key);
    setContent(note === "new" ? "" : note.content);
    setEditing(note);
  }

  async function save() {
    try {
      if (editing === "new") {
        await api("/api/memory", {
          method: "POST",
          body: JSON.stringify({ scope: agentId ? "agent" : "company", agent_id: agentId ?? null, key: title, content }),
        });
      } else if (editing) {
        await api(`/api/memory/${editing.id}`, { method: "PATCH", body: JSON.stringify({ key: title, content }) });
      }
      setEditing(null);
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't save the note.");
    }
  }

  async function remove(note: MemoryNote) {
    try {
      await api(`/api/memory/${note.id}`, { method: "DELETE" });
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't delete the note.");
    }
  }

  return (
    <div>
      {isAdmin && (
        <div className="mb-3 flex justify-end">
          <Button size="sm" onClick={() => open("new")}>
            <Plus /> Add note
          </Button>
        </div>
      )}
      {!notes && notesError ? (
        <LoadError error={notesError} onRetry={() => void mutate()} />
        ) : !notes ? (
        <Skeleton className="h-24 w-full rounded-xl" />
      ) : notes.length === 0 ? (
        <p className="rounded-2xl border border-dashed px-6 py-10 text-center text-sm text-muted-foreground">{emptyText}</p>
      ) : (
        <ul className="divide-y rounded-2xl border" aria-label="Memory notes">
          {notes.map((n) => {
            const src = SOURCE[n.source] ?? OTHER;
            const Icon = src.icon;
            return (
              <li key={n.id} className="group flex items-start gap-3 p-3 text-sm">
                <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-label={src.label} />
                <div className="min-w-0 flex-1">
                  <p className="font-medium">{n.key}</p>
                  <p className="whitespace-pre-wrap text-muted-foreground">{n.content}</p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {src.label} · {ago(n.updated_at)}
                  </p>
                </div>
                {isAdmin && (
                  <div className="flex shrink-0 gap-0.5 md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100">
                    <Button variant="ghost" size="icon-sm" aria-label={`Edit ${n.key}`} onClick={() => open(n)}>
                      <Pencil />
                    </Button>
                    <ConfirmButton variant="ghost" size="icon-sm" aria-label={`Delete ${n.key}`} title="Delete this memory note?" description="The agent forgets it from its next run on. This can’t be undone." onConfirm={() => remove(n)}>
                      <Trash2 />
                    </ConfirmButton>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <Dialog open={editing !== null} onOpenChange={(o) => !o && setEditing(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{editing === "new" ? "New note" : "Edit note"}</DialogTitle>
          </DialogHeader>
          <form
            className="flex flex-col gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              void save();
            }}
          >
            <div className="space-y-1.5">
              <Label htmlFor="note-title">Title</Label>
              <Input id="note-title" required value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Pricing policy" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="note-content">Note</Label>
              <Textarea
                id="note-content"
                required
                rows={5}
                value={content}
                onChange={(e) => setContent(e.target.value)}
                placeholder="e.g. Never quote below Rs 30,000 setup without asking the Board."
              />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setEditing(null)}>
                Cancel
              </Button>
              <Button type="submit" disabled={!title.trim() || !content.trim()}>
                Save
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
