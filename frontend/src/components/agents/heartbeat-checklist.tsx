"use client";

import { useState } from "react";
import { ListChecks } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { describeCron } from "@/lib/cron";

/** Agent → Instructions: a standing checklist the agent works through on every heartbeat. */
export function HeartbeatChecklist({
  value,
  cron,
  canEdit,
  onSave,
}: {
  value: string;
  cron: string | null;
  canEdit: boolean;
  onSave: (checklist: string) => Promise<boolean>;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const text = draft ?? value;
  return (
    <div className="mt-6 rounded-xl border p-4">
      <p className="flex items-center gap-2 font-medium">
        <ListChecks className="size-4 text-muted-foreground" /> Heartbeat checklist
      </p>
      <p className="mt-0.5 text-sm text-muted-foreground">
        {cron
          ? `Worked through ${describeCron(cron).toLowerCase()}, even when the inbox is empty. Each heartbeat with a checklist is one AI run.`
          : "Set a heartbeat schedule with Edit (top right) for the checklist to run."}
      </p>
      <Textarea
        className="mt-3 font-mono text-xs"
        rows={5}
        value={text}
        readOnly={!canEdit}
        placeholder={"- Check Approvals older than a day and remind the Board\n- Nudge blocked tasks\n- Look for replies from leads"}
        onChange={(e) => setDraft(e.target.value)}
        aria-label="Heartbeat checklist"
      />
      {canEdit && (
        <div className="mt-2 flex justify-end gap-2">
          <Button variant="outline" size="sm" disabled={draft === null} onClick={() => setDraft(null)}>
            Discard
          </Button>
          <Button
            size="sm"
            disabled={saving || draft === null}
            onClick={async () => {
              setSaving(true);
              const ok = await onSave(text.trim());
              setSaving(false);
              if (ok) setDraft(null);
            }}
          >
            Save checklist
          </Button>
        </div>
      )}
    </div>
  );
}
