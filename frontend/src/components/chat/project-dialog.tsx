"use client";

import { useState } from "react";
import { toast } from "sonner";
import { selectClass } from "@/components/agents/agent-form";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useAgents } from "@/hooks/use-agents";
import { api, ApiError } from "@/lib/api";
import type { ChatProject, ProjectColor } from "@/lib/types";
import { cn } from "@/lib/utils";

export const PROJECT_COLORS: Record<ProjectColor, { label: string; value: string }> = {
  "": { label: "None", value: "transparent" },
  blue: { label: "Blue", value: "#3b82f6" },
  green: { label: "Green", value: "var(--status-good)" },
  amber: { label: "Amber", value: "var(--status-warning)" },
  red: { label: "Red", value: "var(--status-critical)" },
  violet: { label: "Violet", value: "#8b5cf6" },
};
const EMOJIS = ["📁", "💼", "💎", "🧵", "🏭", "📈", "🤝", "📣", "🧠", "🛠️", "🎯", "📝"];

type Draft = { name: string; emoji: string; color: ProjectColor; instructions: string; default_agent_id: string };

function draftOf(p?: ChatProject | null): Draft {
  return {
    name: p?.name ?? "",
    emoji: p?.emoji ?? "📁",
    color: p?.color ?? "",
    instructions: p?.instructions ?? "",
    default_agent_id: p?.default_agent_id ? String(p.default_agent_id) : "",
  };
}

/** Create or edit a chat project: name, emoji, colour, instructions every chat in it follows, default agent. */
export function ProjectDialog({
  open,
  project,
  onClose,
  onSaved,
}: {
  open: boolean;
  project?: ChatProject | null;
  onClose: () => void;
  onSaved: (p: ChatProject) => void;
}) {
  const { data: agents } = useAgents();
  const [draft, setDraft] = useState<Draft>(draftOf(project));
  const [busy, setBusy] = useState(false);
  // Reset the form whenever the dialog opens for a different project.
  const [openedFor, setOpenedFor] = useState<string | null>(null);
  const key = open ? String(project?.id ?? "new") : null;
  if (key !== openedFor) {
    setOpenedFor(key);
    if (key) setDraft(draftOf(project));
  }

  async function save() {
    setBusy(true);
    try {
      const body = { ...draft, name: draft.name.trim(), default_agent_id: draft.default_agent_id ? Number(draft.default_agent_id) : null };
      const saved = project
        ? await api<ChatProject>(`/api/projects/${project.id}`, { method: "PATCH", body: JSON.stringify(body) })
        : await api<ChatProject>("/api/projects", { method: "POST", body: JSON.stringify(body) });
      toast.success(project ? "Project saved" : `Project “${saved.name}” created`);
      onSaved(saved);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't save the project.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{project ? "Edit project" : "New project"}</DialogTitle>
          <DialogDescription>Group related chats. Every chat in the project follows its instructions. Only you can see your projects.</DialogDescription>
        </DialogHeader>
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (draft.name.trim()) void save();
          }}
        >
          <div>
            <Label htmlFor="p-name">Name</Label>
            <Input id="p-name" value={draft.name} maxLength={80} placeholder="Diamond sector outreach" autoFocus onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
          </div>
          <div>
            <Label>Icon</Label>
            <div className="mt-1 flex flex-wrap gap-1" role="radiogroup" aria-label="Project icon">
              {EMOJIS.map((em) => (
                <button
                  key={em}
                  type="button"
                  role="radio"
                  aria-checked={draft.emoji === em}
                  aria-label={`Icon ${em}`}
                  onClick={() => setDraft({ ...draft, emoji: em })}
                  className={cn("flex size-8 items-center justify-center rounded-md border text-base hover:bg-muted", draft.emoji === em && "border-foreground bg-muted")}
                >
                  {em}
                </button>
              ))}
            </div>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <Label htmlFor="p-color">Colour</Label>
              <select id="p-color" className={cn(selectClass, "mt-1")} value={draft.color} onChange={(e) => setDraft({ ...draft, color: e.target.value as ProjectColor })}>
                {(Object.keys(PROJECT_COLORS) as ProjectColor[]).map((c) => (
                  <option key={c} value={c}>
                    {PROJECT_COLORS[c].label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <Label htmlFor="p-agent">New chats go to</Label>
              <select id="p-agent" className={cn(selectClass, "mt-1")} value={draft.default_agent_id} onChange={(e) => setDraft({ ...draft, default_agent_id: e.target.value })}>
                <option value="">Chief</option>
                {(agents ?? [])
                  .filter((a) => a.status !== "terminated" && !a.is_chief)
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.avatar} {a.name}
                    </option>
                  ))}
              </select>
            </div>
          </div>
          <div>
            <Label htmlFor="p-instr">Instructions</Label>
            <Textarea
              id="p-instr"
              rows={5}
              maxLength={8000}
              value={draft.instructions}
              placeholder={"For example: We target Surat diamond manufacturers. Write in Gujarati or simple English. Keep messages under 80 words, no hard selling."}
              onChange={(e) => setDraft({ ...draft, instructions: e.target.value })}
            />
            <p className="mt-1 text-xs text-muted-foreground">The agent reads these in every chat of this project.</p>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy || !draft.name.trim()}>
              {project ? "Save" : "Create project"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
