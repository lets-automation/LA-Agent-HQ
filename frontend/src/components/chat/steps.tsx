"use client";

import { useState } from "react";
import { AlertCircle, Check, ChevronRight, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import type { Step } from "@/lib/types";

/** Collapsible list of the agent's actions ("Searched web: …", "Assigned task to …"). */
export function Steps({ steps, live }: { steps: Step[]; live: boolean }) {
  const [open, setOpen] = useState(false);
  if (steps.length === 0) return null;
  const running = steps.find((s) => s.status === "running");
  const label = live && running ? running.summary : `${steps.length} action${steps.length === 1 ? "" : "s"}`;
  return (
    <div className="mb-2">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted"
        aria-expanded={open}
      >
        {live && running ? <Loader2 className="size-3 animate-spin" /> : <Check className="size-3" />}
        <span className="max-w-[60vw] truncate">{label}</span>
        <ChevronRight className={cn("size-3 transition-transform", open && "rotate-90")} />
      </button>
      {open && (
        <ul className="mt-2 space-y-1 border-l pl-3">
          {steps.map((s) => (
            <li key={s.id} className="flex items-start gap-2 text-xs text-muted-foreground">
              {s.status === "running" ? (
                <Loader2 className="mt-0.5 size-3 shrink-0 animate-spin" />
              ) : s.status === "error" ? (
                <AlertCircle className="mt-0.5 size-3 shrink-0 text-destructive" />
              ) : (
                <Check className="mt-0.5 size-3 shrink-0 text-emerald-600" />
              )}
              <span className="break-all">{s.summary}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
