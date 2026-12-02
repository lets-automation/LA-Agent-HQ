"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR, { useSWRConfig } from "swr";
import { AlertTriangle, Check, CheckCircle2, Globe, Mail, Megaphone, MessageCircle, Pencil, Send, Terminal, X, XCircle, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { Approval } from "@/lib/types";
import { cn } from "@/lib/utils";

const ACTION: Record<string, { label: string; icon: typeof Send }> = {
  send_whatsapp: { label: "Send WhatsApp message", icon: MessageCircle },
  send_email: { label: "Send email", icon: Mail },
  post_linkedin: { label: "Post on LinkedIn", icon: Megaphone },
  http_request: { label: "Call external API", icon: Globe },
  delegate_to_claude_code: { label: "Start Claude Code session", icon: Terminal },
};

function useRefreshApprovals() {
  const { mutate } = useSWRConfig();
  return () => mutate((k) => typeof k === "string" && (k.startsWith("/api/approvals") || k === "/api/today"));
}

/** Human label for a payload field: "json_body" -> "Json body". */
const fieldLabel = (k: string) => (k.charAt(0).toUpperCase() + k.slice(1)).replaceAll("_", " ");

export function ApprovalReview({ approval, compact }: { approval: Approval; compact?: boolean }) {
  const me = useMe();
  const refresh = useRefreshApprovals();
  const [editing, setEditing] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const meta = ACTION[approval.action_type] ?? { label: approval.action_type, icon: Send };
  const Icon = meta.icon;
  const editable = Object.entries(approval.payload).filter(([, v]) => typeof v === "string") as [string, string][];

  async function decide(path: "approve" | "reject", body: object) {
    setBusy(true);
    try {
      const done = await api<Approval>(`/api/approvals/${approval.id}/${path}`, { method: "POST", body: JSON.stringify(body) });
      if (path === "reject") toast.success("Rejected. The agent has been told why.");
      else if (done.status === "executed") toast.success("Approved and done.");
      else toast.error(`Approved, but it failed: ${done.result}`);
      setEditing(false);
      setRejecting(false);
      await refresh();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't save your decision.");
    } finally {
      setBusy(false);
    }
  }

  const pending = approval.status === "pending";
  return (
    <div className={cn("rounded-2xl border bg-card p-4 text-sm", pending && "border-amber-500/40 bg-amber-500/5")}>
      <div className="flex items-start gap-3">
        <div className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-muted">
          <Icon className="size-4" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-xs text-muted-foreground">
            {approval.agent_avatar} {approval.agent_name ?? "An agent"} wants to · {ago(approval.created_at)}
            {approval.task_id && (
              <>
                {" · "}
                <Link href={`/tasks/${approval.task_id}`} className="underline">
                  task #{approval.task_id}
                </Link>
              </>
            )}
          </p>
          <p className="font-medium">{meta.label}</p>
        </div>
        {approval.status === "executing" && (
          <span className="inline-flex items-center gap-1 text-xs text-muted-foreground" role="status">
            <Loader2 className="size-3.5 animate-spin" /> Sending…
          </span>
        )}
        {approval.status === "executed" && (
          <span className="inline-flex items-center gap-1 text-xs">
            <CheckCircle2 className="size-3.5" style={{ color: "var(--status-good)" }} /> Done
          </span>
        )}
        {approval.status === "failed" && (
          <span className="inline-flex items-center gap-1 text-xs">
            <AlertTriangle className="size-3.5" style={{ color: "var(--status-critical)" }} /> Failed
          </span>
        )}
        {approval.status === "rejected" && (
          <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
            <XCircle className="size-3.5" /> Rejected
          </span>
        )}
      </div>

      <div className={cn("mt-3 rounded-xl bg-muted/40 p-3 whitespace-pre-wrap", compact && "max-h-48 overflow-y-auto")}>{approval.preview}</div>
      {approval.result && <p className="mt-2 text-xs text-muted-foreground">Outcome: {approval.result}</p>}
      {approval.comment && <p className="mt-1 text-xs text-muted-foreground">Board comment: {approval.comment}</p>}

      {pending && me.role === "admin" && (
        <div className="mt-3 flex flex-wrap gap-2">
          <Button size="sm" disabled={busy} onClick={() => void decide("approve", {})}>
            <Check /> Approve
          </Button>
          {editable.length > 0 && (
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => {
                setDraft(Object.fromEntries(editable));
                setEditing(true);
              }}
            >
              <Pencil /> Edit
            </Button>
          )}
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => setRejecting(true)}>
            <X /> Reject
          </Button>
        </div>
      )}
      {pending && me.role !== "admin" && <p className="mt-3 text-xs text-muted-foreground">Waiting for an admin to approve.</p>}

      <Dialog open={editing} onOpenChange={setEditing}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>Edit, then approve</DialogTitle>
            <DialogDescription>Your edited version is what gets sent.</DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-3">
            {Object.entries(draft).map(([k, v]) => (
              <div key={k} className="space-y-1.5">
                <Label htmlFor={`edit-${k}`}>{fieldLabel(k)}</Label>
                {v.length > 80 || v.includes("\n") ? (
                  <Textarea id={`edit-${k}`} rows={6} value={v} onChange={(e) => setDraft((d) => ({ ...d, [k]: e.target.value }))} />
                ) : (
                  <Input id={`edit-${k}`} value={v} onChange={(e) => setDraft((d) => ({ ...d, [k]: e.target.value }))} />
                )}
              </div>
            ))}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditing(false)}>
              Cancel
            </Button>
            <Button disabled={busy} onClick={() => void decide("approve", { edits: draft })}>
              Approve edited version
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={rejecting} onOpenChange={setRejecting}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Reject?</DialogTitle>
            <DialogDescription>Nothing is sent. Tell the agent why so it can do better next time.</DialogDescription>
          </DialogHeader>
          <Textarea rows={3} value={comment} onChange={(e) => setComment(e.target.value)} placeholder="e.g. Too pushy — soften the tone." />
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

/** Chat card with the approval's live state. */
export function ApprovalCard({ approvalId }: { approvalId: number }) {
  const { data, error: dataError, mutate: dataReload } = useSWR<Approval>(`/api/approvals/${approvalId}`);
  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void dataReload()} />;
  if (!data) return <Skeleton className="h-28 w-full rounded-2xl" />;
  return <ApprovalReview approval={data} compact />;
}
