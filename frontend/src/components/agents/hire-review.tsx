"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR, { useSWRConfig } from "swr";
import { Check, ChevronDown, Pencil, UserPlus, X } from "lucide-react";
import { toast } from "sonner";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { describeCron } from "@/lib/cron";
import { usd } from "@/lib/format";
import type { AgentSpec, Hire } from "@/lib/types";
import { cn } from "@/lib/utils";
import { AgentForm } from "./agent-form";

/** Refresh everything a hire decision changes. */
function useRefreshAfterDecision() {
  const { mutate } = useSWRConfig();
  return () =>
    mutate((key) => typeof key === "string" && (key.startsWith("/api/hires") || key.startsWith("/api/agents") || key.startsWith("/api/approvals") || key === "/api/today"));
}

const STATUS = {
  pending: { label: "Waiting for your approval", cls: "border-amber-500/40 bg-amber-500/5" },
  approved: { label: "Approved", cls: "" },
  rejected: { label: "Rejected", cls: "opacity-80" },
} as const;

/** A hire proposal with Approve / Edit / Reject. */
export function HireReview({ hire, compact }: { hire: Hire; compact?: boolean }) {
  const me = useMe();
  const refresh = useRefreshAfterDecision();
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(!compact);
  const [editing, setEditing] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [comment, setComment] = useState("");
  const s = hire.spec;
  const isAdmin = me.role === "admin";

  async function decide(path: "approve" | "reject", body: object) {
    setBusy(true);
    try {
      await api(`/api/hires/${hire.id}/${path}`, { method: "POST", body: JSON.stringify(body) });
      toast.success(path === "approve" ? `${s.name} has joined the team.` : "Hire rejected.");
      setEditing(false);
      setRejecting(false);
      await refresh();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't save your decision.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={cn("rounded-2xl border bg-card p-4 text-sm", STATUS[hire.status].cls)}>
      <div className="flex items-start gap-3">
        <div className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-muted text-lg">{s.avatar || "🤖"}</div>
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
            <UserPlus className="size-3.5" /> Hire proposal from {hire.proposed_by} · {STATUS[hire.status].label}
          </p>
          <p className="mt-0.5 font-medium">
            {s.name} <span className="font-normal text-muted-foreground">— {s.title}</span>
          </p>
          <p className="mt-1 text-muted-foreground">{hire.reason}</p>
        </div>
      </div>

      {compact && (
        <button type="button" onClick={() => setOpen((o) => !o)} className="mt-2 inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
          <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} /> {open ? "Hide details" : "Show details"}
        </button>
      )}
      {open && (
        <dl className="mt-3 grid gap-x-4 gap-y-2 rounded-xl bg-muted/40 p-3 text-xs sm:grid-cols-2">
          <div>
            <dt className="text-muted-foreground">Reports to</dt>
            <dd>{hire.manager_name}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Model</dt>
            <dd className="font-mono">{s.model}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Schedule</dt>
            <dd>{describeCron(s.heartbeat_cron)}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Monthly budget</dt>
            <dd>{usd(s.monthly_budget_usd, 2)}</dd>
          </div>
          <div className="sm:col-span-2">
            <dt className="text-muted-foreground">Tools</dt>
            <dd className="font-mono">{s.tools.join(", ") || "none"}</dd>
          </div>
          <div className="sm:col-span-2">
            <dt className="text-muted-foreground">Instructions</dt>
            <dd className="mt-1 max-h-40 overflow-y-auto font-mono whitespace-pre-wrap">{s.system_prompt}</dd>
          </div>
        </dl>
      )}

      {hire.comment && <p className="mt-2 text-xs text-muted-foreground">Board comment: {hire.comment}</p>}

      {hire.status === "pending" && isAdmin && (
        <div className="mt-3 flex flex-wrap gap-2">
          <Button size="sm" disabled={busy} onClick={() => void decide("approve", {})}>
            <Check /> Approve
          </Button>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => setEditing(true)}>
            <Pencil /> Edit
          </Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => setRejecting(true)}>
            <X /> Reject
          </Button>
        </div>
      )}
      {hire.status === "pending" && !isAdmin && <p className="mt-3 text-xs text-muted-foreground">Only an admin can approve hires.</p>}
      {hire.status === "approved" && hire.agent_id && (
        <Link href={`/agents/${hire.agent_id}`} className={cn(buttonVariants({ size: "sm", variant: "outline" }), "mt-3")}>
          Open {s.name}&rsquo;s profile
        </Link>
      )}

      <Dialog open={editing} onOpenChange={setEditing}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Edit before hiring</DialogTitle>
            <DialogDescription>Change anything, then approve. The agent starts with these settings.</DialogDescription>
          </DialogHeader>
          <AgentForm
            initial={s}
            submitLabel="Approve with changes"
            busy={busy}
            onCancel={() => setEditing(false)}
            onSubmit={(edited: AgentSpec) => void decide("approve", { edits: edited })}
          />
        </DialogContent>
      </Dialog>

      <Dialog open={rejecting} onOpenChange={setRejecting}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Reject this hire?</DialogTitle>
            <DialogDescription>Tell {hire.proposed_by} why, so it can plan around it.</DialogDescription>
          </DialogHeader>
          <Textarea value={comment} onChange={(e) => setComment(e.target.value)} placeholder="e.g. Not this quarter — the Research Analyst can cover it." rows={3} />
          <DialogFooter>
            <Button variant="outline" onClick={() => setRejecting(false)}>
              Cancel
            </Button>
            <Button variant="destructive" disabled={busy} onClick={() => void decide("reject", { comment })}>
              Reject
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/** Chat card: loads the hire's live state. */
export function HireCard({ hireId }: { hireId: number }) {
  const { data, error } = useSWR<Hire>(`/api/hires/${hireId}`);
  if (error) return <div className="rounded-xl border p-3 text-sm text-muted-foreground">Hire proposal #{hireId} is no longer available.</div>;
  if (!data) return <Skeleton className="h-24 w-full rounded-2xl" />;
  return <HireReview hire={data} compact />;
}
