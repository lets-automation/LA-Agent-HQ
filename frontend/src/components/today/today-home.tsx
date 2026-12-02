"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRight, CheckCircle2, ClipboardCheck, KanbanSquare, MessageCircleQuestion, RotateCcw } from "lucide-react";
import { ATTENTION_ICON, attentionItems, useRetryRun } from "@/components/activity/needs-attention";
import { HireReview } from "@/components/agents/hire-review";
import { ApprovalReview } from "@/components/approvals/approval-review";
import { LoadError } from "@/components/load-error";
import { AgentStateBadge, StatusChip, TONE_COLOR, type Tone } from "@/components/status";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useMe } from "@/hooks/use-me";
import { useToday } from "@/hooks/use-today";
import { ago, plainText, usd } from "@/lib/format";
import type { TodayData } from "@/lib/types";
import { cn } from "@/lib/utils";

const SHOWN_NEEDS = 6; // cards before "Show all"

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** "Good morning" / "afternoon" / "evening" and "Wednesday, 2 December", in the company's time zone. */
function dayParts(tz: string | undefined): { greeting: string; date: string } {
  const now = new Date();
  const hour = Number(new Intl.DateTimeFormat("en-GB", { hour: "numeric", hourCycle: "h23", timeZone: tz }).format(now));
  const greeting = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  const date = new Intl.DateTimeFormat("en-IN", { weekday: "long", day: "numeric", month: "long", timeZone: tz }).format(now);
  return { greeting, date };
}

function clock(iso: string, tz: string): string {
  return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: tz }).format(new Date(iso));
}

function Avatar({ emoji, className }: { emoji: string | null | undefined; className?: string }) {
  return (
    <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-xl bg-muted text-lg", className)} aria-hidden>
      {emoji || "🤖"}
    </span>
  );
}

function SectionTitle({
  id,
  tone,
  title,
  count,
  note,
  action,
}: {
  id: string;
  tone: Tone;
  title: string;
  count?: number;
  note?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
      <span className="size-2.5 rounded-full" style={{ background: TONE_COLOR[tone] }} aria-hidden />
      <h2 id={id} className="text-lg font-semibold tracking-tight">
        {title}
      </h2>
      {count !== undefined && <span className="text-sm text-muted-foreground tabular-nums">{count}</span>}
      {note && <span className="text-sm text-muted-foreground">{note}</span>}
      {action && <span className="ml-auto">{action}</span>}
    </div>
  );
}

const linkClass = "inline-flex items-center gap-1 text-sm font-medium underline-offset-4 hover:underline";

function cardShell(extra?: string) {
  return cn("flex flex-col gap-3 rounded-2xl border bg-card p-4 text-sm", extra);
}

/** Needs you: approvals, agents' questions, problems, hires and finished work waiting for your review. */
function NeedsYou({ data }: { data: TodayData }) {
  const me = useMe();
  const retry = useRetryRun();
  const [all, setAll] = useState(false);
  const n = data.needs_you;
  const cards: { key: string; node: React.ReactNode }[] = [
    ...n.approvals.map((a) => ({ key: `a${a.id}`, node: <ApprovalReview approval={a} compact /> })),
    ...n.questions.map((q) => ({
      key: `q${q.message_id}`,
      node: (
        <article className={cardShell()} aria-label={`Question from ${q.agent_name ?? "an agent"}`}>
          <div className="flex items-center gap-2">
            <StatusChip tone="needs" icon={MessageCircleQuestion}>
              Question
            </StatusChip>
            <span className="ml-auto text-xs text-muted-foreground">{ago(q.created_at)}</span>
          </div>
          <p className="text-xs text-muted-foreground">
            {q.agent_avatar} {q.agent_name ?? "An agent"} asks
          </p>
          <p className="line-clamp-5">{plainText(q.question)}</p>
          <Link href={`/c/${q.conversation_id}`} className={cn(buttonVariants({ size: "sm" }), "mt-auto self-start")}>
            Answer in chat
          </Link>
        </article>
      ),
    })),
    ...attentionItems(n.problems).map((item) => {
      const { icon } = ATTENTION_ICON[item.kind];
      const tone: Tone = item.kind === "blocked_task" || item.kind === "stuck_run" ? "needs" : "failed";
      return {
        key: item.key,
        node: (
          <article className={cardShell()} aria-label={item.title}>
            <div className="flex items-center gap-2">
              <StatusChip tone={tone} icon={icon}>
                {item.kind === "blocked_task" ? "Blocked" : item.kind === "stuck_run" ? "Stuck" : "Failed"}
              </StatusChip>
              {item.at && <span className="ml-auto text-xs text-muted-foreground">{ago(item.at)}</span>}
            </div>
            <p className="font-medium">{item.title}</p>
            {item.detail && <p className="line-clamp-4 text-muted-foreground">{item.detail}</p>}
            <div className="mt-auto flex flex-wrap items-center gap-3">
              {item.retryRunId && me.role === "admin" && (
                <Button size="sm" variant="outline" onClick={() => void retry(item.retryRunId!)}>
                  <RotateCcw /> Retry now
                </Button>
              )}
              {item.link && (
                <Link href={item.link.href} className={linkClass}>
                  {item.kind === "failed_run" ? `Open ${item.link.label}` : item.link.label}
                </Link>
              )}
            </div>
          </article>
        ),
      };
    }),
    ...n.hires.map((h) => ({ key: `h${h.id}`, node: <HireReview hire={h} compact /> })),
    ...n.review.map((t) => ({
      key: `r${t.id}`,
      node: (
        <article className={cardShell()} aria-label={`Ready for review: ${t.title}`}>
          <div className="flex items-center gap-2">
            <StatusChip tone="needs" icon={ClipboardCheck}>
              Ready for review
            </StatusChip>
            <span className="ml-auto text-xs text-muted-foreground">{ago(t.updated_at)}</span>
          </div>
          <p className="font-medium">{t.title}</p>
          <p className="text-xs text-muted-foreground">
            {t.agent_avatar} {t.agent_name ?? "An agent"} finished this for you
          </p>
          <Link href={`/tasks/${t.id}`} className={cn(buttonVariants({ size: "sm", variant: "outline" }), "mt-auto self-start")}>
            Review
          </Link>
        </article>
      ),
    })),
  ];
  const more = n.approvals_total - n.approvals.length + (n.hires_total - n.hires.length) + (n.review_total - n.review.length);
  const shown = all ? cards : cards.slice(0, SHOWN_NEEDS);

  return (
    <section aria-labelledby="needs-you" className="space-y-4">
      <SectionTitle
        id="needs-you"
        tone="needs"
        title="Needs you"
        count={data.counts.needs_you}
        action={
          (n.approvals_total > 0 || n.hires_total > 0) && (
            <Link href="/approvals" className={linkClass}>
              Approvals <ArrowRight className="size-3.5" />
            </Link>
          )
        }
      />
      {cards.length === 0 ? (
        <div className="flex items-center gap-3 rounded-2xl border bg-card p-4 text-sm">
          <CheckCircle2 className="size-5 shrink-0" style={{ color: "var(--status-good)" }} aria-hidden />
          <span>
            <span className="font-medium">Nothing needs you right now.</span>{" "}
            <span className="text-muted-foreground">Approvals, questions and problems show up here.</span>
          </span>
        </div>
      ) : (
        <ul className="grid items-start gap-4 md:grid-cols-2 xl:grid-cols-3" aria-label="Things waiting for you">
          {shown.map((c) => (
            <li key={c.key} className="min-w-0">
              {c.node}
            </li>
          ))}
        </ul>
      )}
      {(cards.length > SHOWN_NEEDS || more > 0) && (
        <div className="flex flex-wrap items-center gap-4 text-sm">
          {cards.length > SHOWN_NEEDS && (
            <Button variant="outline" size="sm" onClick={() => setAll(!all)} aria-expanded={all}>
              {all ? "Show fewer" : `Show all ${cards.length}`}
            </Button>
          )}
          {more > 0 && (
            <span className="text-muted-foreground">
              {plural(more, "more item", "more items")} on{" "}
              <Link href="/approvals" className={linkClass}>
                Approvals
              </Link>{" "}
              and{" "}
              <Link href="/tasks" className={linkClass}>
                Tasks
              </Link>
            </span>
          )}
        </div>
      )}
    </section>
  );
}

function WorkingNow({ data }: { data: TodayData }) {
  return (
    <section aria-labelledby="working-now" className="rounded-2xl border bg-card p-5">
      <SectionTitle id="working-now" tone="working" title="Working now" count={data.working.length} />
      {data.working.length === 0 ? (
        <p className="mt-3 text-sm text-muted-foreground">No one is working right now.</p>
      ) : (
        <ul className="mt-4 space-y-3.5">
          {data.working.map((w) => {
            const href = w.task_id ? `/tasks/${w.task_id}` : w.conversation_id ? `/c/${w.conversation_id}` : "/activity";
            return (
              <li key={w.run_id} className="flex items-center gap-3">
                <Avatar emoji={w.agent_avatar} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium" title={w.label}>
                    {w.label}
                  </span>
                  <span className="flex items-center gap-1.5 truncate text-sm text-muted-foreground">
                    <span
                      className={cn("size-1.5 shrink-0 rounded-full", w.status === "running" && "animate-pulse")}
                      style={{ background: w.status === "running" ? TONE_COLOR.working : TONE_COLOR.idle }}
                      aria-hidden
                    />
                    <span className="truncate">
                      {w.agent_name ?? "An agent"} ·{" "}
                      {w.status === "queued"
                        ? `waiting to start · queued ${ago(w.queued_at)}`
                        : `${plural(w.steps, "step", "steps")} so far · started ${ago(w.started_at)}`}
                    </span>
                  </span>
                </span>
                <Link href={href} className={linkClass} aria-label={`Open: ${w.label}`}>
                  Open
                </Link>
              </li>
            );
          })}
        </ul>
      )}
      <div className="mt-5 border-t pt-4">
        <h3 className="text-sm font-medium text-muted-foreground">Later today</h3>
        {data.later.length === 0 ? (
          <p className="mt-2 text-sm text-muted-foreground">{data.paused ? "The company is paused: scheduled work waits." : "Nothing else scheduled today."}</p>
        ) : (
          <ul className="mt-2 space-y-2 text-sm">
            {data.later.map((l) => (
              <li key={`${l.at}-${l.kind}-${l.label}-${l.agent_id}`} className="flex items-center gap-3">
                <span className="w-12 shrink-0 text-muted-foreground tabular-nums">{clock(l.at, data.timezone)}</span>
                <span className="min-w-0 flex-1 truncate" title={l.label}>
                  {l.label}
                </span>
                {l.agent_name && (
                  <span className="max-w-[45%] shrink-0 truncate text-muted-foreground">
                    {l.agent_avatar} {l.agent_name}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function Delivered({ data }: { data: TodayData }) {
  return (
    <section aria-labelledby="delivered" className="rounded-2xl border bg-card p-5">
      <SectionTitle
        id="delivered"
        tone="done"
        title="Delivered"
        count={data.counts.delivered}
        note="since yesterday"
        action={
          <Link href="/tasks" className={linkClass}>
            <KanbanSquare className="size-3.5" /> Tasks
          </Link>
        }
      />
      {data.delivered.length === 0 ? (
        <p className="mt-3 text-sm text-muted-foreground">Nothing delivered since yesterday yet.</p>
      ) : (
        <ul className="-mx-2 mt-3">
          {data.delivered.map((d) => {
            const review = d.task_status === "review";
            return (
              <li key={d.id}>
                <Link href={`/deliverables/${d.id}`} className="flex items-center gap-3 rounded-xl px-2 py-2.5 transition-colors hover:bg-muted/60">
                  <Avatar emoji={d.agent_avatar} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium" title={d.title}>
                      {d.title}
                    </span>
                    <span className="block truncate text-sm text-muted-foreground">
                      {d.agent_name ?? "An agent"} · {ago(d.created_at)}
                    </span>
                  </span>
                  <StatusChip tone={review ? "needs" : "done"} icon={review ? ClipboardCheck : CheckCircle2}>
                    {review ? "In review" : "Done"}
                  </StatusChip>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function Team({ data }: { data: TodayData }) {
  const { spent, limit, engine } = data.spend;
  return (
    <section aria-labelledby="your-team" className="rounded-2xl border bg-card p-5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 id="your-team" className="text-lg font-semibold tracking-tight">
          Your team
        </h2>
        <span className="text-sm text-muted-foreground">{plural(data.team.length, "agent", "agents")}</span>
        <span className="text-sm text-muted-foreground sm:ml-auto">
          This month: {usd(spent)}
          {limit > 0 ? ` of ${usd(limit, 0)}` : ""} · running on {engine === "API key" ? "your API key" : `your ${engine}`}
        </span>
      </div>
      <ul className="mt-4 flex flex-wrap gap-2">
        {data.team.map((m) => (
          <li key={m.id}>
            <Link
              href={`/agents/${m.id}`}
              title={m.doing ? `Now: ${m.doing}` : m.title}
              className="inline-flex min-h-11 items-center gap-2 rounded-xl border bg-background py-1.5 pr-2.5 pl-1.5 text-sm transition-colors hover:bg-muted/60"
            >
              <Avatar emoji={m.avatar} className="size-8 text-base" />
              <span className="font-medium">{m.name}</span>
              <AgentStateBadge state={m.state} />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Option A home: a greeting with the day's summary, the ask box, then what needs you, live work, results and the team. */
export function TodayHome({ ask, suggestions, onSuggest }: { ask: React.ReactNode; suggestions: string[]; onSuggest: (s: string) => void }) {
  const me = useMe();
  const { data, error, mutate } = useToday();
  const { greeting, date } = dayParts(data?.timezone);
  const c = data?.counts;

  return (
    <div className="mx-auto w-full max-w-6xl space-y-8 px-4 py-6 md:px-8 md:py-10">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm text-muted-foreground">{date}</p>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight md:text-3xl">
            {greeting}, {me.name.split(" ")[0]}
          </h1>
          {c ? (
            <p className="mt-2 text-muted-foreground">
              {c.needs_you ? plural(c.needs_you, "thing needs you", "things need you") : "Nothing needs you"} ·{" "}
              {plural(c.working, "agent working", "agents working")} · {plural(c.delivered, "result since yesterday", "results since yesterday")}
            </p>
          ) : (
            <Skeleton className="mt-3 h-5 w-80 max-w-full" />
          )}
        </div>
        <Link href="/tasks" className={buttonVariants({ variant: "outline" })}>
          <KanbanSquare /> Open tasks board
        </Link>
      </header>

      <div className="space-y-3">
        {ask}
        <div className="flex flex-wrap gap-2">
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => onSuggest(s)}
              className="min-h-10 rounded-full border px-3.5 py-1.5 text-left text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              {s}
            </button>
          ))}
        </div>
      </div>

      {error && !data && <LoadError error={error} what="today's overview" onRetry={() => void mutate()} />}
      {!data && !error && (
        <div className="space-y-4" aria-busy="true" aria-label="Loading today's overview">
          <Skeleton className="h-6 w-40" />
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            <Skeleton className="h-40 rounded-2xl" />
            <Skeleton className="h-40 rounded-2xl" />
            <Skeleton className="hidden h-40 rounded-2xl xl:block" />
          </div>
        </div>
      )}
      {data && (
        <>
          <NeedsYou data={data} />
          <div className="grid items-start gap-4 lg:grid-cols-2">
            <WorkingNow data={data} />
            <Delivered data={data} />
          </div>
          <Team data={data} />
        </>
      )}
    </div>
  );
}
