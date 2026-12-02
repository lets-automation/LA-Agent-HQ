"use client";

import useSWR from "swr";
import { BellOff, Clock, Mail, MessageCircle } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { LeadMessageRow, LeadRow } from "@/lib/types";

function inHours(iso: string): string {
  const h = (new Date(iso).getTime() - Date.now()) / 3_600_000;
  if (h <= 0) return "due now";
  if (h < 1) return `in ${Math.ceil(h * 60)} min`;
  if (h < 48) return `in ${Math.round(h)} h`;
  return `in ${Math.round(h / 24)} days`;
}

/** The WhatsApp/email thread with one lead, and where its follow-up sequence stands. */
export function LeadConversation({ leadId, onClose, onChanged }: { leadId: number | null; onClose: () => void; onChanged: () => void }) {
  const { data, mutate, error: dataError } = useSWR<{ lead: LeadRow; messages: LeadMessageRow[] }>(leadId ? `/api/leads/${leadId}/messages` : null, {
    refreshInterval: 15_000,
  });
  const lead = data?.lead;

  async function stop() {
    try {
      await api(`/api/leads/${leadId}/followups/stop`, { method: "POST" });
      toast.success("Follow-ups stopped for this lead");
      await mutate();
      onChanged();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't stop follow-ups.");
    }
  }

  return (
    <Sheet open={leadId !== null} onOpenChange={(o) => !o && onClose()}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-md">
        <SheetHeader className="border-b p-4">
          <SheetTitle>{lead?.company ?? "Conversation"}</SheetTitle>
          <SheetDescription>{lead ? [lead.phone, lead.email, lead.city].filter(Boolean).join(" · ") || "No contact details" : " "}</SheetDescription>
          {lead?.next_followup_at ? (
            <div className="mt-2 flex items-center justify-between gap-2 rounded-lg bg-muted px-3 py-2 text-sm">
              <span className="flex items-center gap-2">
                <Clock className="size-4 text-muted-foreground" /> Follow-up {lead.followup_step} {inHours(lead.next_followup_at)}
              </span>
              <Button size="sm" variant="ghost" onClick={() => void stop()}>
                <BellOff className="size-4" /> Stop
              </Button>
            </div>
          ) : lead && lead.status === "replied" ? (
            <p className="mt-2 text-sm text-muted-foreground">They replied, so follow-ups stopped. The Sales Writer drafts the answer for your approval.</p>
          ) : null}
        </SheetHeader>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
          {!data && dataError ? (
            <LoadError error={dataError} onRetry={() => void mutate()} />
            ) : !data ? (
            <Skeleton className="h-40 w-full" />
          ) : data.messages.length === 0 ? (
            <p className="py-10 text-center text-sm text-muted-foreground">No messages yet. Approved WhatsApp and email messages, and their replies, show up here.</p>
          ) : (
            data.messages.map((m) => {
              const Icon = m.channel === "email" ? Mail : MessageCircle;
              const mine = m.direction === "out";
              return (
                <div key={m.id} className={`flex ${mine ? "justify-end" : "justify-start"}`}>
                  <div className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm ${mine ? "bg-primary text-primary-foreground" : "bg-muted"}`}>
                    <p className="whitespace-pre-wrap">{m.body}</p>
                    <p className={`mt-1 flex items-center gap-1 text-[11px] ${mine ? "text-primary-foreground/70" : "text-muted-foreground"}`}>
                      <Icon className="size-3" /> {mine ? "Us" : "Them"} · {ago(m.created_at)}
                    </p>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
