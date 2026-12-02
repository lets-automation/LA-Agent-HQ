"use client";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import useSWR from "swr";
import { Blocks, ChevronRight, Gamepad2, Hash, MessageCircle, Plus, Search, Send, type LucideIcon } from "lucide-react";
import { LoadError } from "@/components/load-error";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import type { ChannelStatus, FollowupSettings, McpServerRow, TelegramStatus } from "@/lib/types";
import { cn } from "@/lib/utils";
import { ChatChannels } from "./chat-channels";
import { AddAppDialog } from "./add-app-dialog";
import { AppTile } from "./app-tile";
import { TelegramSettings } from "./telegram-settings";
import { WhatsAppSettings } from "./whatsapp-settings";

type Kind = "messaging" | "apps";
type State = "connected" | "attention" | "off" | "setup";
type Plugin = { id: string; name: string; kind: Kind; description: string; detail: string; state: State; stateLabel: string; icon: LucideIcon; tint: string };

const FILTERS: { id: "all" | Kind; label: string }[] = [
  { id: "all", label: "All" },
  { id: "messaging", label: "Messaging" },
  { id: "apps", label: "Apps" },
];
const STATE_STYLE: Record<State, string> = {
  connected: "text-[color:var(--status-good)] bg-[color:color-mix(in_oklab,var(--status-good)_12%,transparent)]",
  attention: "text-[color:var(--status-warning)] bg-[color:color-mix(in_oklab,var(--status-warning)_14%,transparent)]",
  off: "text-muted-foreground bg-muted",
  setup: "text-muted-foreground bg-muted",
};

function channelState(st: ChannelStatus | undefined, setupHint: string): Pick<Plugin, "state" | "stateLabel" | "detail"> {
  if (!st?.configured) return { state: "setup", stateLabel: "Set up", detail: setupHint };
  if (!st.linked) return { state: "attention", stateLabel: "Not linked", detail: "Ready: link your account to start." };
  return { state: "connected", stateLabel: "Connected", detail: st.external_id ? `Linked as ${st.external_id}` : "Linked" };
}

/** Settings → Plugins: every connection in one list (messaging channels + connected apps), each with its settings. */
export function PluginsPanel() {
  const followups = useSWR<FollowupSettings>("/api/leads/followups");
  const telegram = useSWR<TelegramStatus>("/api/telegram");
  const channels = useSWR<Record<string, ChannelStatus>>("/api/channels");
  const apps = useSWR<McpServerRow[]>("/api/mcp");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | Kind>("all");
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const router = useRouter();

  const plugins = useMemo<Plugin[]>(() => {
    const inbound = followups.data?.inbound;
    const waConfigured = !!(inbound?.cloud_send || inbound?.webhook_send);
    const tg = telegram.data;
    const list: Plugin[] = [
      {
        id: "whatsapp", name: "WhatsApp", kind: "messaging", icon: MessageCircle, tint: "var(--status-good)",
        description: "Message leads, get their replies, automatic follow-ups, and chat with your agents.",
        ...(waConfigured
          ? { state: "connected", stateLabel: "Connected",
              detail: `${inbound?.cloud_send ? "Meta Cloud API" : "Webhook"} · follow-ups ${followups.data?.enabled ? "on" : "off"}` }
          : { state: "setup", stateLabel: "Set up", detail: "Not connected yet: drafts are copied by hand." }),
      },
      {
        id: "telegram", name: "Telegram", kind: "messaging", icon: Send, tint: "var(--chart-series)",
        description: "Alerts, one-tap approvals, voice notes and chat with the Chief from your phone.",
        ...(!tg?.configured
          ? { state: "setup", stateLabel: "Set up", detail: "Needs a bot token from @BotFather." }
          : tg.linked
            ? { state: "connected", stateLabel: "Connected", detail: tg.username ? `Linked to @${tg.username}` : "Linked" }
            : { state: "attention", stateLabel: "Not linked", detail: `Bot ${tg.bot ? `@${tg.bot} ` : ""}ready: link your chat.` }),
      },
      {
        id: "slack", name: "Slack", kind: "messaging", icon: Hash, tint: "#8b5cf6",
        description: "Talk to your agents and approve actions from a Slack DM.",
        ...channelState(channels.data?.slack, "Needs a Slack app (bot + app token)."),
      },
      {
        id: "discord", name: "Discord", kind: "messaging", icon: Gamepad2, tint: "#6366f1",
        description: "Talk to your agents and approve actions from a Discord DM.",
        ...channelState(channels.data?.discord, "Needs a Discord bot token."),
      },
    ] as Plugin[];
    for (const a of apps.data ?? []) {
      list.push({
        id: `app:${a.id}`, name: a.label, kind: "apps", icon: Blocks, tint: "var(--muted-foreground)",
        description: a.transport === "http" ? (a.url ?? "Connected app") : "Runs on this server",
        ...(!a.enabled
          ? { state: "off", stateLabel: "Off", detail: `${a.tools.length} tools · turned off` }
          : a.last_error
            ? { state: "attention", stateLabel: "Problem", detail: a.last_error }
            : a.signin === "required"
              ? { state: "attention", stateLabel: "Needs sign-in", detail: `${a.tools.length} tools · sign-in needed before agents can use it` }
              : {
                  state: "connected",
                  stateLabel: "Connected",
                  detail: `${a.tools.length} tools${a.signin === "signed_in" && a.oauth?.account ? ` · signed in as ${a.oauth.account}` : ""}`,
                }),
      } as Plugin);
    }
    return list;
  }, [followups.data, telegram.data, channels.data, apps.data]);

  const loading = !followups.data && !telegram.data && !channels.data && !apps.data;
  const failed = followups.error ?? telegram.error ?? channels.error ?? apps.error;
  const q = query.trim().toLowerCase();
  const shown = plugins.filter((p) => (filter === "all" || p.kind === filter) && (!q || `${p.name} ${p.description} ${p.detail}`.toLowerCase().includes(q)));
  const yours = shown.filter((p) => p.state !== "setup");
  const available = shown.filter((p) => p.state === "setup");
  const current = plugins.find((p) => p.id === open) ?? null;

  function retryAll() {
    void Promise.all([followups.mutate(), telegram.mutate(), channels.mutate(), apps.mutate()]);
  }

  function row(p: Plugin) {
    return (
      <li key={p.id}>
        <button type="button" onClick={() => (p.kind === "apps" ? router.push(`/settings/apps/${p.id.slice(4)}`) : setOpen(p.id))} className="flex w-full items-center gap-3 rounded-lg px-2 py-3 text-left transition-colors hover:bg-muted/50">
          {p.kind === "apps" ? (
            <AppTile name={p.name} size="sm" />
          ) : (
            <span className="flex size-9 shrink-0 items-center justify-center rounded-lg" style={{ background: `color-mix(in oklab, ${p.tint} 14%, transparent)` }}>
              <p.icon className="size-4.5" style={{ color: p.tint }} aria-hidden />
            </span>
          )}
          <span className="min-w-0 flex-1">
            <span className="block truncate font-medium">{p.name}</span>
            <span className="block truncate text-xs text-muted-foreground">
              {p.kind === "apps" ? "Connected app" : "Messaging"} · {p.detail}
            </span>
          </span>
          {p.state !== "setup" && (
            <span className={cn("hidden shrink-0 rounded-md px-2 py-0.5 text-xs font-medium sm:inline", STATE_STYLE[p.state])}>{p.stateLabel}</span>
          )}
          <span className="flex shrink-0 items-center gap-0.5 text-sm text-muted-foreground">
            {p.state === "setup" ? "Set up" : "Manage"} <ChevronRight className="size-4" aria-hidden />
          </span>
        </button>
      </li>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-48 flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search plugins" aria-label="Search plugins" className="pl-9" />
        </div>
        <div className="flex rounded-lg bg-muted p-0.5" role="group" aria-label="Show">
          {FILTERS.map((f) => (
            <button
              key={f.id}
              type="button"
              aria-pressed={filter === f.id}
              onClick={() => setFilter(f.id)}
              className={cn("rounded-md px-3 py-1 text-sm transition-colors", filter === f.id ? "bg-background font-medium shadow-sm" : "text-muted-foreground hover:text-foreground")}
            >
              {f.label}
            </button>
          ))}
        </div>
        <Button onClick={() => setAdding(true)}>
          <Plus /> Add app
        </Button>
      </div>

      {failed && <LoadError error={failed} what="some plugins" onRetry={retryAll} />}
      {loading ? (
        <Skeleton className="h-48 w-full rounded-2xl" />
      ) : shown.length === 0 ? (
        <p className="py-8 text-center text-sm text-muted-foreground">No plugins match “{query}”.</p>
      ) : (
        <>
          {yours.length > 0 && (
            <section aria-label="Your plugins">
              <h2 className="mb-1 px-2 text-sm font-medium">Your plugins</h2>
              <ul className="divide-y">{yours.map(row)}</ul>
            </section>
          )}
          {available.length > 0 && (
            <section aria-label="Available">
              <h2 className="mb-1 px-2 text-sm font-medium">Available</h2>
              <ul className="divide-y">{available.map(row)}</ul>
            </section>
          )}
        </>
      )}

      <Sheet open={open !== null} onOpenChange={(o) => !o && setOpen(null)}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>{current?.name}</SheetTitle>
            <SheetDescription>{current?.description}</SheetDescription>
          </SheetHeader>
          <div className="space-y-6 px-4 pb-6">
            {open === "whatsapp" && (
              <>
                <WhatsAppSettings />
                <div>
                  <h3 className="mb-2 text-sm font-medium">Chat with your agents from your own WhatsApp</h3>
                  <ChatChannels only="whatsapp" />
                </div>
              </>
            )}
            {open === "telegram" && <TelegramSettings />}
            {open === "slack" && <ChatChannels only="slack" />}
            {open === "discord" && <ChatChannels only="discord" />}
          </div>
        </SheetContent>
      </Sheet>
      <AddAppDialog open={adding} onOpenChange={setAdding} />
    </div>
  );
}
