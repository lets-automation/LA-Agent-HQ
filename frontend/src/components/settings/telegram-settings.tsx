"use client";

import { useState } from "react";
import useSWR from "swr";
import { CheckCircle2, ExternalLink, Loader2, Send } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, ApiError } from "@/lib/api";
import type { TelegramStatus } from "@/lib/types";

/** Settings → Plugins → Telegram: approvals with buttons, alerts and reports on your phone, and chat with the Chief. */
export function TelegramSettings() {
  const { data, mutate, error: dataError } = useSWR<TelegramStatus>("/api/telegram", { refreshInterval: (d) => (d && !d.linked && d.configured ? 5000 : 0) });
  const [linkUrl, setLinkUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<unknown>, ok?: string) {
    setBusy(true);
    try {
      await fn();
      if (ok) toast.success(ok);
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void mutate()} />;

  if (!data) return <Skeleton className="h-24 w-full" />;
  if (!data.configured)
    return (
      <div className="space-y-2 text-sm">
        <p>Get approvals with ✅/❌ buttons, alerts and agent reports on your phone, and chat with the Chief from Telegram.</p>
        <ol className="list-decimal space-y-1 pl-5 text-muted-foreground">
          <li>In Telegram, open @BotFather, send /newbot and follow the steps.</li>
          <li>
            Put the token it gives you in <code className="rounded bg-muted px-1">.env</code> as{" "}
            <code className="rounded bg-muted px-1">TELEGRAM_BOT_TOKEN=…</code>
          </li>
          <li>
            Run <code className="rounded bg-muted px-1">docker compose up -d api</code>, then come back here and tap Connect.
          </li>
        </ol>
      </div>
    );
  if (data.linked)
    return (
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="flex items-center gap-2 text-sm">
          <CheckCircle2 className="size-4" style={{ color: "var(--status-good)" }} /> Connected to @{data.bot}
          {data.username ? ` as @${data.username}` : ""}
        </p>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" disabled={busy} onClick={() => void run(() => api("/api/telegram/test", { method: "POST" }), "Test message sent")}>
            <Send className="size-4" /> Send test
          </Button>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => void run(() => api("/api/telegram/link", { method: "DELETE" }), "Disconnected")}>
            Disconnect
          </Button>
        </div>
      </div>
    );
  return (
    <div className="space-y-3 text-sm">
      <p>Connect your Telegram to get approvals, alerts and reports there, and to chat with the Chief.</p>
      {linkUrl ? (
        <div className="flex flex-wrap items-center gap-3">
          <a href={linkUrl} target="_blank" rel="noopener noreferrer" className={buttonVariants()}>
            Open @{data.bot} in Telegram <ExternalLink className="size-4" />
          </a>
          <span className="flex items-center gap-2 text-muted-foreground" role="status">
            <Loader2 className="size-4 animate-spin" /> Tap Start in Telegram. This updates by itself.
          </span>
        </div>
      ) : (
        <Button
          disabled={busy}
          onClick={() =>
            void run(async () => {
              const r = await api<{ url: string }>("/api/telegram/link", { method: "POST" });
              setLinkUrl(r.url);
              window.open(r.url, "_blank", "noopener,noreferrer");
            })
          }
        >
          Connect Telegram
        </Button>
      )}
    </div>
  );
}
