"use client";

import { useState } from "react";
import useSWR from "swr";
import { CheckCircle2, Copy, MessageCircle } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api, ApiError } from "@/lib/api";
import type { ChannelStatus } from "@/lib/types";

const INFO = {
  slack: { label: "Slack", setup: "Create a Slack app with Socket Mode, a bot token (xoxb-…, chat:write, im:history) and an app token (xapp-…). Add SLACK_BOT_TOKEN and SLACK_APP_TOKEN to .env." },
  discord: { label: "Discord", setup: "Create a bot in the Discord developer portal and add DISCORD_BOT_TOKEN to .env. Then DM the bot." },
  whatsapp: { label: "WhatsApp", setup: "Needs WhatsApp sending set up (Cloud API or webhook) and incoming replies connected (see WhatsApp & follow-ups)." },
} as const;

export type ChannelName = keyof typeof INFO;
type Name = ChannelName;

/** Settings → Plugins → Chat channels: talk to your agents and approve actions from Slack, Discord or your own WhatsApp. */
export function ChatChannels({ only }: { only?: Name } = {}) {
  const { data, mutate, error: dataError } = useSWR<Record<Name, ChannelStatus>>("/api/channels");
  const [codes, setCodes] = useState<Partial<Record<Name, string>>>({});
  const [number, setNumber] = useState("");

  async function run(fn: () => Promise<unknown>, ok?: string) {
    try {
      await fn();
      if (ok) toast.success(ok);
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Something went wrong.");
    }
  }

  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void mutate()} />;

  if (!data) return <Skeleton className="h-32 w-full" />;
  return (
    <div className="space-y-3">
      <p className={only ? "sr-only" : "text-sm text-muted-foreground"}>
        Same as the Telegram bot: chat with the Chief or any agent (<code className="rounded bg-muted px-1">/agent Sales Writer</code>), get approvals with
        buttons, alerts and reports.
      </p>
      {(Object.keys(INFO) as Name[]).filter((name) => !only || name === only).map((name) => {
        const st = data[name];
        return (
          <div key={name} className="rounded-xl border p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="flex items-center gap-2 font-medium">
                <MessageCircle className="size-4 text-muted-foreground" /> {INFO[name].label}
                {st.linked && (
                  <span className="flex items-center gap-1 text-xs font-normal text-muted-foreground">
                    <CheckCircle2 className="size-3.5" style={{ color: "var(--status-good)" }} /> connected
                  </span>
                )}
              </p>
              {st.configured && st.linked && (
                <Button size="sm" variant="outline" onClick={() => void run(() => api(`/api/channels/${name}/link`, { method: "DELETE" }), "Disconnected")}>
                  Disconnect
                </Button>
              )}
            </div>
            {!st.configured ? (
              <p className="mt-1 text-sm text-muted-foreground">{INFO[name].setup}</p>
            ) : st.linked ? null : name === "whatsapp" ? (
              <div className="mt-2 flex flex-wrap gap-2">
                <Input className="max-w-xs" value={number} placeholder="Your WhatsApp number, +91 …" onChange={(e) => setNumber(e.target.value)} aria-label="Your WhatsApp number" />
                <Button size="sm" onClick={() => void run(() => api("/api/channels/whatsapp/link", { method: "POST", body: JSON.stringify({ number }) }), "WhatsApp linked")}>
                  Link my number
                </Button>
              </div>
            ) : codes[name] ? (
              <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
                DM the bot in {INFO[name].label}:
                <code className="rounded bg-muted px-2 py-1">link {codes[name]}</code>
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label="Copy"
                  onClick={() => void navigator.clipboard.writeText(`link ${codes[name]}`).then(() => toast.success("Copied"))}
                >
                  <Copy />
                </Button>
                <Button size="sm" variant="ghost" onClick={() => void mutate()}>
                  I sent it
                </Button>
              </div>
            ) : (
              <Button
                size="sm"
                className="mt-2"
                onClick={() =>
                  void run(async () => {
                    const r = await api<{ code: string }>(`/api/channels/${name}/link`, { method: "POST", body: JSON.stringify({}) });
                    setCodes((c) => ({ ...c, [name]: r.code }));
                  })
                }
              >
                Connect {INFO[name].label}
              </Button>
            )}
          </div>
        );
      })}
    </div>
  );
}
