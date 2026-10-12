"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import useSWR, { useSWRConfig } from "swr";
import { toast } from "sonner";
import { selectClass } from "@/components/agents/agent-form";
import { Skeleton } from "@/components/ui/skeleton";
import { useAgents } from "@/hooks/use-agents";
import { useChats } from "@/hooks/use-chats";
import { useMe } from "@/hooks/use-me";
import { api, ApiError, streamPost, type UploadedFile } from "@/lib/api";
import type { ChatEvent, ChatMessage, Conversation } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Composer } from "./composer";
import { MessageBubble } from "./message";

type ConversationDetail = { conversation: Conversation; messages: ChatMessage[] };

const SUGGESTIONS = [
  "Plan this week's goals for winning more textile clients",
  "We need someone to track competitor AI agencies in Gujarat",
  "Research the top 10 diamond companies in Surat",
  "Draft a LinkedIn post about our WhatsApp automation work",
];

function applyEvent(messages: ChatMessage[], ev: ChatEvent): ChatMessage[] {
  const last = messages[messages.length - 1];
  const patchLast = (fn: (m: ChatMessage) => ChatMessage) =>
    last && last.role === "assistant" ? [...messages.slice(0, -1), fn(last)] : messages;
  switch (ev.type) {
    case "start": {
      const base = messages.filter((m) => m.id > 0); // drop the optimistic user message
      return [...base, ...(ev.user_message ? [ev.user_message] : []), ev.assistant_message];
    }
    case "text":
      return patchLast((m) => ({ ...m, content: m.content + ev.text }));
    case "step":
      return patchLast((m) => {
        const step = { id: ev.id, tool: ev.tool, summary: ev.summary, status: ev.status };
        const exists = m.steps.some((s) => s.id === ev.id);
        return { ...m, steps: exists ? m.steps.map((s) => (s.id === ev.id ? step : s)) : [...m.steps, step] };
      });
    case "card":
      return patchLast((m) => ({ ...m, cards: [...m.cards, ev.card] }));
    case "done":
      return patchLast(() => ev.message);
    default:
      return messages;
  }
}

/** ChatGPT-style conversation with an agent. Without `conversationId` it starts a new chat on first send. */
export function ChatView({ conversationId }: { conversationId?: number }) {
  const me = useMe();
  const { mutate: refreshChats } = useChats();
  const { mutate } = useSWRConfig();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { data: agents } = useAgents();
  const [pickedAgent, setPickedAgent] = useState<number | null>(Number(searchParams.get("agent")) || null);
  const [convId, setConvId] = useState<number | undefined>(conversationId);
  const abortRef = useRef<AbortController | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streaming, setStreaming] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);

  // A reply still being written server-side (e.g. after a reload) -> poll until it completes.
  const serverBusy = !streaming && messages.some((m) => m.status === "streaming");
  const { data, error, isLoading } = useSWR<ConversationDetail>(convId ? `/api/conversations/${convId}` : null, {
    // Agents post reports/questions into chats in the background; poll gently to show them.
    refreshInterval: serverBusy ? 2000 : streaming ? 0 : 10_000,
    revalidateOnFocus: false,
  });

  // Adopt server data whenever it changes and we're not mid-stream (local state is authoritative while streaming).
  const [syncedData, setSyncedData] = useState<ConversationDetail | undefined>(undefined);
  if (data && !streaming && data !== syncedData) {
    setSyncedData(data);
    setMessages(data.messages);
  }

  // "New chat" (or Ctrl+K) while this view started a chat on "/" and swapped the URL: start fresh.
  const [prevPath, setPrevPath] = useState(pathname);
  if (pathname !== prevPath) {
    setPrevPath(pathname);
    if (pathname === "/" && !conversationId && convId) {
      setConvId(undefined);
      setMessages([]);
      setStreaming(false);
    }
  }
  useEffect(() => {
    if (!convId) abortRef.current?.abort();
  }, [convId]);
  useEffect(() => () => abortRef.current?.abort(), []);

  useEffect(() => {
    const el = scrollRef.current;
    if (el && stickToBottom.current) el.scrollTop = el.scrollHeight;
  }, [messages]);

  const picked = agents?.find((a) => a.id === pickedAgent) ?? agents?.find((a) => a.is_chief);
  const agentAvatar = data?.conversation.agent_avatar ?? picked?.avatar ?? "🧭";
  const agentName = data?.conversation.agent_name ?? picked?.name ?? "Chief";

  const run = useCallback(
    async (id: number, path: string, body: unknown) => {
      const controller = new AbortController();
      abortRef.current = controller;
      setStreaming(true);
      stickToBottom.current = true;
      try {
        await streamPost<ChatEvent>(
          path,
          body,
          (ev) => {
            if (ev.type === "title") void refreshChats();
            else setMessages((prev) => applyEvent(prev, ev));
            if (ev.type === "card") void mutate("/api/approvals/summary");
          },
          controller.signal,
        );
      } catch (err) {
        toast.error(err instanceof ApiError ? err.message : "Couldn't send your message.");
        setMessages((prev) => prev.filter((m) => m.id > 0));
      } finally {
        if (!controller.signal.aborted) {
          // Refresh the cached chat first so the stale copy never overwrites what was just streamed.
          await mutate(`/api/conversations/${id}`).catch(() => undefined);
          setStreaming(false);
        }
        void refreshChats();
      }
    },
    [mutate, refreshChats],
  );

  async function send(content: string, files: UploadedFile[]) {
    let id = convId;
    const optimistic: ChatMessage = {
      id: -Date.now(),
      role: "user",
      content,
      attachments: files.map((f) => ({ id: f.id, filename: f.filename, mime: f.mime, size: f.size })),
      steps: [],
      cards: [],
      status: "complete",
      error: null,
      cost_usd: 0,
      created_at: null,
    };
    setMessages((prev) => [...prev, optimistic]);
    if (!id) {
      try {
        const conv = await api<Conversation>("/api/conversations", { method: "POST", body: JSON.stringify({ agent_id: pickedAgent }) });
        id = conv.id;
        setConvId(id);
        window.history.replaceState(null, "", `/c/${id}`);
      } catch (err) {
        toast.error(err instanceof ApiError ? err.message : "Couldn't start a chat.");
        setMessages([]);
        return;
      }
    }
    await run(id, `/api/conversations/${id}/messages`, { content, file_ids: files.map((f) => f.id) });
  }

  async function regenerate() {
    if (!convId) return;
    setMessages((prev) => (prev[prev.length - 1]?.role === "assistant" ? prev.slice(0, -1) : prev));
    await run(convId, `/api/conversations/${convId}/regenerate`, undefined);
  }

  if (convId && error && messages.length === 0) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-sm text-muted-foreground">
        {error instanceof ApiError ? error.message : "Couldn't load this chat."}
      </div>
    );
  }

  const empty = !convId && messages.length === 0;
  const busy = streaming || serverBusy;

  if (empty) {
    return (
      <div className="flex h-full flex-col items-center justify-center px-4 pb-10">
        <div className="w-full max-w-2xl">
          <h1 className="text-center text-2xl font-semibold tracking-tight md:text-3xl">Good to see you, {me.name.split(" ")[0]}.</h1>
          <p className="mt-2 text-center text-sm text-muted-foreground">
            {picked && !picked.is_chief
              ? `Chat directly with ${picked.name} — ${picked.role_description}`
              : "What should the company work on? Your Chief agent will plan, hire and delegate."}
          </p>
          <div className="mt-8">
            <div className="mb-2 flex items-center gap-2 px-1 text-sm">
              <label htmlFor="chat-agent" className="text-muted-foreground">
                Chat with
              </label>
              <select
                id="chat-agent"
                className={cn(selectClass, "h-8 w-auto")}
                value={picked?.id ?? ""}
                onChange={(e) => setPickedAgent(Number(e.target.value) || null)}
              >
                {(agents ?? []).map((a) => (
                  <option key={a.id} value={a.id} disabled={a.status !== "active"}>
                    {a.avatar} {a.name}
                    {a.status !== "active" ? ` (${a.status})` : ""}
                  </option>
                ))}
              </select>
            </div>
            <Composer onSend={send} busy={busy} placeholder={`Message ${picked?.is_chief === false ? picked.name : "the Chief"}…`} autoFocus />
          </div>
          <div className="mt-4 grid gap-2 sm:grid-cols-2">
            {SUGGESTIONS.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => void send(s, [])}
                className="rounded-2xl border px-4 py-3 text-left text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                {s}
              </button>
            ))}
          </div>
        </div>
      </div>
    );
  }

  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");
  return (
    <div className="flex h-full flex-col">
      <div className="hidden h-12 shrink-0 items-center gap-2 border-b px-4 md:flex">
        <span className="text-lg" aria-hidden>
          {agentAvatar}
        </span>
        <span className="truncate text-sm font-medium">{data?.conversation.title ?? "New chat"}</span>
        <span className="text-xs text-muted-foreground">· with {agentName}</span>
      </div>
      <div
        ref={scrollRef}
        className="min-h-0 flex-1 overflow-y-auto"
        onScroll={(e) => {
          const el = e.currentTarget;
          stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-6 px-4 py-6">
          {isLoading && messages.length === 0
            ? Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-16 w-full rounded-2xl" />)
            : messages.map((m) => (
                <MessageBubble
                  key={m.id}
                  m={m}
                  avatar={agentAvatar}
                  live={m.status === "streaming"}
                  onRegenerate={m.id === lastAssistant?.id && !busy ? () => void regenerate() : undefined}
                />
              ))}
        </div>
      </div>
      <div className="mx-auto w-full max-w-3xl shrink-0 px-4 pb-4">
        <Composer onSend={send} busy={busy} placeholder={`Message ${agentName}…`} />
        <p className="mt-2 text-center text-[11px] text-muted-foreground">Agents can make mistakes. External actions always wait for your approval.</p>
      </div>
    </div>
  );
}
