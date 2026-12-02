"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { useEffect, useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { AlertCircle, Check, CirclePause, CirclePlay, MessageSquare, Play, ShieldQuestion, Sparkles, Square } from "lucide-react";
import { selectClass } from "@/components/agents/agent-form";
import { NeedsAttention } from "@/components/activity/needs-attention";
import { RunList } from "@/components/runs/run-list";
import { useAgents } from "@/hooks/use-agents";
import { usd } from "@/lib/format";
import type { ActivityEvent, RunRow } from "@/lib/types";
import { cn } from "@/lib/utils";

const MAX_EVENTS = 200;

function describe(e: ActivityEvent): { icon: typeof Play; text: string; tone?: "error" | "good" } {
  const who = e.agent ?? "An agent";
  switch (e.type) {
    case "run_started":
      return { icon: Play, text: `${who} started working (${e.trigger}${e.task_id ? ` · task #${e.task_id}` : ""})` };
    case "run_step":
      return e.status === "running"
        ? { icon: Sparkles, text: `${who}: ${e.summary}` }
        : { icon: e.status === "error" ? AlertCircle : Check, text: `${who}: ${e.summary}`, tone: e.status === "error" ? "error" : undefined };
    case "run_finished":
      return {
        icon: e.status === "failed" ? AlertCircle : Square,
        text: `${who} finished — ${e.status}${e.cost_usd ? ` · ${usd(e.cost_usd)}` : ""}${e.error ? ` · ${e.error}` : e.summary ? ` · ${e.summary}` : ""}`,
        tone: e.status === "failed" ? "error" : "good",
      };
    case "run_board_message":
      return { icon: MessageSquare, text: `${who} posted to the Board's chat` };
    case "approval_created":
      return { icon: ShieldQuestion, text: `${who} asks for approval: ${e.preview}` };
    case "approval_decided":
      return { icon: Check, text: `Approval #${e.approval_id} ${e.status}` };
    case "company_paused":
      return { icon: CirclePause, text: "Company paused (kill switch)", tone: "error" };
    case "company_resumed":
      return { icon: CirclePlay, text: "Company resumed", tone: "good" };
    default:
      return { icon: Sparkles, text: e.type };
  }
}

export default function ActivityPage() {
  usePageTitle("Activity");
  const { data: agents } = useAgents();
  const [agentId, setAgentId] = useState("");
  const [feed, setFeed] = useState<ActivityEvent[]>([]);
  const [live, setLive] = useState(false);
  const { data: runs, mutate: refreshRuns, error: runsError } = useSWR<RunRow[]>(`/api/runs?limit=40${agentId ? `&agent_id=${agentId}` : ""}`, { refreshInterval: 30_000 });

  useEffect(() => {
    const source = new EventSource(`/api/activity/stream${agentId ? `?agent_id=${agentId}` : ""}`);
    source.onopen = () => setLive(true);
    source.onerror = () => setLive(false); // EventSource reconnects by itself
    source.onmessage = (msg) => {
      const event = JSON.parse(msg.data) as ActivityEvent;
      if (event.type === "run_card") return; // the step / approval lines already say it
      setFeed((prev) => [event, ...prev].slice(0, MAX_EVENTS));
      if (event.type === "run_finished" || event.type === "run_started") void refreshRuns();
    };
    return () => source.close();
  }, [agentId, refreshRuns]);

  return (
    <div className="mx-auto w-full max-w-6xl px-4 py-6 md:px-8 md:py-10">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-2xl font-semibold tracking-tight">Activity</h1>
        <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground" aria-live="polite">
          <span className={cn("size-2 rounded-full", live ? "animate-pulse" : "")} style={{ background: live ? "var(--status-good)" : "var(--muted-foreground)" }} />
          {live ? "Live" : "Connecting…"}
        </span>
        <select
          className={cn(selectClass, "h-8 w-52")}
          value={agentId}
          onChange={(e) => {
            setAgentId(e.target.value);
            setFeed([]);
          }}
          aria-label="Filter by agent"
        >
          <option value="">All agents</option>
          {(agents ?? []).map((a) => (
            <option key={a.id} value={a.id}>
              {a.avatar} {a.name}
            </option>
          ))}
        </select>
      </div>
      <NeedsAttention />

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <section>
          <h2 className="mb-3 font-medium">Live feed</h2>
          {feed.length === 0 ? (
            <div className="rounded-2xl border border-dashed px-6 py-10 text-center text-sm text-muted-foreground">
              Waiting for activity. Agents show up here the moment they start working.
            </div>
          ) : (
            <ol className="max-h-[70vh] space-y-1 overflow-y-auto rounded-2xl border p-2" aria-label="Live feed">
              {feed.map((e, i) => {
                const d = describe(e);
                const Icon = d.icon;
                return (
                  <li key={`${e.ts}-${i}`} className="flex items-start gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-muted/40">
                    <Icon
                      className="mt-0.5 size-4 shrink-0"
                      style={{ color: d.tone === "error" ? "var(--status-critical)" : d.tone === "good" ? "var(--status-good)" : undefined }}
                    />
                    <span className="min-w-0 flex-1 break-words">
                      {d.text}
                      {e.task_id && e.type === "run_started" && (
                        <Link href={`/tasks/${e.task_id}`} className="ml-1 text-xs underline">
                          open
                        </Link>
                      )}
                    </span>
                    <time className="shrink-0 text-xs text-muted-foreground tabular-nums">
                      {new Date(e.ts).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
                    </time>
                  </li>
                );
              })}
            </ol>
          )}
        </section>
        <section>
          <h2 className="mb-3 font-medium">Recent runs</h2>
          <RunList runs={runs} showAgent error={runsError} onRetry={() => void refreshRuns()} />
        </section>
      </div>
    </div>
  );
}
