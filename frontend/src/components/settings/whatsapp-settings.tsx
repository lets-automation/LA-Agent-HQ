"use client";

import { useState } from "react";
import useSWR from "swr";
import { CheckCircle2, Loader2, MinusCircle } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { selectClass } from "@/components/agents/agent-form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useAgents } from "@/hooks/use-agents";
import { api, ApiError } from "@/lib/api";
import type { FollowupSettings } from "@/lib/types";

function Status({ on, label }: { on: boolean; label: string }) {
  return (
    <li className="flex items-center gap-2 text-sm">
      {on ? <CheckCircle2 className="size-3.5" style={{ color: "var(--status-good)" }} /> : <MinusCircle className="size-3.5 text-muted-foreground" />}
      <span className={on ? "" : "text-muted-foreground"}>{label}</span>
    </li>
  );
}

function Form({ data, onSaved }: { data: FollowupSettings; onSaved: () => void }) {
  const { data: agents } = useAgents();
  const [enabled, setEnabled] = useState(data.enabled);
  const [delays, setDelays] = useState(data.delays_hours.map(String));
  const [agentId, setAgentId] = useState(data.agent_id ? String(data.agent_id) : "");
  const [saving, setSaving] = useState(false);

  async function save() {
    setSaving(true);
    try {
      const hours = delays.map((d) => Number(d)).filter((h) => Number.isFinite(h) && h > 0);
      await api("/api/leads/followups", { method: "PUT", body: JSON.stringify({ enabled, delays_hours: hours, agent_id: agentId ? Number(agentId) : null }) });
      toast.success("Follow-up settings saved");
      onSaved();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't save.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-4">
      <label className="flex items-center justify-between gap-3">
        <span>
          <span className="block text-sm font-medium">Automatic follow-ups</span>
          <span className="block text-xs text-muted-foreground">
            After a message goes out, the agent drafts a follow-up when it&rsquo;s due. Each one still waits for your approval. A reply stops the
            sequence.
          </span>
        </span>
        <Switch checked={enabled} onCheckedChange={setEnabled} aria-label="Automatic follow-ups" />
      </label>
      <div>
        <Label className="text-xs text-muted-foreground">Wait before each follow-up (hours)</Label>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          {delays.map((d, i) => (
            <div key={i} className="flex items-center gap-1">
              <span className="text-xs text-muted-foreground">#{i + 1}</span>
              <Input
                type="number"
                min={1}
                className="w-20 tabular-nums"
                value={d}
                aria-label={`Hours before follow-up ${i + 1}`}
                onChange={(e) => setDelays(delays.map((x, j) => (j === i ? e.target.value : x)))}
              />
            </div>
          ))}
          {delays.length < 6 && (
            <Button size="sm" variant="ghost" onClick={() => setDelays([...delays, "168"])}>
              Add
            </Button>
          )}
          {delays.length > 1 && (
            <Button size="sm" variant="ghost" onClick={() => setDelays(delays.slice(0, -1))}>
              Remove last
            </Button>
          )}
        </div>
        <p className="mt-1 text-xs text-muted-foreground">24 · 48 · 168 means 1 day, then 2 days, then a week.</p>
      </div>
      <div className="max-w-xs">
        <Label htmlFor="fu-agent" className="text-xs text-muted-foreground">
          Who drafts replies and follow-ups
        </Label>
        <select id="fu-agent" className={`${selectClass} mt-1`} value={agentId} onChange={(e) => setAgentId(e.target.value)}>
          <option value="">Automatic (an agent that can send WhatsApp)</option>
          {(agents ?? [])
            .filter((a) => a.status !== "terminated")
            .map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
        </select>
      </div>
      <div className="flex justify-end">
        <Button size="sm" disabled={saving} onClick={() => void save()}>
          {saving ? <Loader2 className="size-4 animate-spin" /> : null} Save
        </Button>
      </div>
    </div>
  );
}

/** Settings → WhatsApp: what's connected (set in .env) and the follow-up sequence. */
export function WhatsAppSettings() {
  const { data, mutate, error: dataError } = useSWR<FollowupSettings>("/api/leads/followups");
  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void mutate()} />;
  if (!data) return <Skeleton className="h-48 w-full" />;
  const i = data.inbound;
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  return (
    <div className="space-y-5">
      <div>
        <p className="text-sm font-medium">Connection (set in .env)</p>
        <ul className="mt-2 space-y-1">
          <Status on={!!(i?.cloud_send || i?.webhook_send)} label={i?.cloud_send ? "Sending via Meta WhatsApp Cloud API" : i?.webhook_send ? "Sending via your WhatsApp webhook" : "Sending not connected (messages are copied manually)"} />
          <Status on={!!(i?.generic || i?.meta)} label={i?.meta ? "Receiving replies from Meta Cloud API" : i?.generic ? "Receiving replies via the inbound webhook" : "Receiving replies not connected"} />
          {i?.cloud_send && <Status on={!!i.template} label={i.template ? `Template for first messages and follow-ups: ${i.template}` : "No template: only replies within 24 h of their message can be sent"} />}
        </ul>
        <p className="mt-2 text-xs text-muted-foreground">
          Reply webhook: <code className="rounded bg-muted px-1">{origin}/api/integrations/whatsapp/inbound</code> (Bearer WHATSAPP_INBOUND_TOKEN) or, for
          Meta, <code className="rounded bg-muted px-1">{origin}/api/integrations/whatsapp/meta</code>. On a server, use your HTTPS domain.
        </p>
      </div>
      <Form key={JSON.stringify(data)} data={data} onSaved={() => void mutate()} />
    </div>
  );
}
