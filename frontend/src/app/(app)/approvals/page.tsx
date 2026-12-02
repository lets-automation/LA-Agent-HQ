"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import useSWR from "swr";
import { ShieldCheck } from "lucide-react";
import { HireReview } from "@/components/agents/hire-review";
import { ApprovalReview } from "@/components/approvals/approval-review";
import { LoadError } from "@/components/load-error";
import { Skeleton } from "@/components/ui/skeleton";
import type { Approval, Hire } from "@/lib/types";

export default function ApprovalsPage() {
  usePageTitle("Approvals");
  const { data: hires, error, isLoading, mutate: reloadHires } = useSWR<Hire[]>("/api/hires", { refreshInterval: 15_000 });
  const { data: actions, error: actionsError, isLoading: loadingActions, mutate: reloadActions } = useSWR<Approval[]>("/api/approvals", { refreshInterval: 10_000 });
  // Never say "Nothing to approve" when we couldn't check: approvals are the main safety control.
  const failed = error ?? actionsError;
  const pending = (hires ?? []).filter((h) => h.status === "pending");
  const pendingActions = (actions ?? []).filter((a) => a.status === "pending");
  const decided = [
    ...(hires ?? []).filter((h) => h.status !== "pending").map((h) => ({ at: h.decided_at ?? "", node: <HireReview key={`h${h.id}`} hire={h} compact /> })),
    ...(actions ?? []).filter((a) => a.status !== "pending").map((a) => ({ at: a.decided_at ?? "", node: <ApprovalReview key={`a${a.id}`} approval={a} compact /> })),
  ]
    .sort((x, y) => y.at.localeCompare(x.at))
    .slice(0, 20);

  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-6 md:px-8 md:py-10">
      <h1 className="text-2xl font-semibold tracking-tight">Approvals</h1>
      <p className="text-sm text-muted-foreground">Hires and external actions (messages, posts, spending) wait here for the Board.</p>

      {failed && <LoadError className="mt-6" error={failed} what="approvals" onRetry={() => void Promise.all([reloadHires(), reloadActions()])} />}

      <section className="mt-6">
        <h2 className="mb-3 font-medium">Waiting for you</h2>
        {failed && pending.length + pendingActions.length === 0 ? (
          <p className="text-sm text-muted-foreground">Can&rsquo;t tell what is waiting until approvals load.</p>
        ) : isLoading || loadingActions ? (
          <Skeleton className="h-40 w-full rounded-2xl" />
        ) : pending.length + pendingActions.length === 0 ? (
          <div className="flex flex-col items-center rounded-2xl border border-dashed px-6 py-12 text-center">
            <ShieldCheck className="size-6 text-muted-foreground" />
            <p className="mt-3 text-sm text-muted-foreground">Nothing to approve. Hire proposals and outgoing messages will show up here.</p>
          </div>
        ) : (
          <div className="space-y-3">
            {pendingActions.map((a) => (
              <ApprovalReview key={`a${a.id}`} approval={a} />
            ))}
            {pending.map((h) => (
              <HireReview key={`h${h.id}`} hire={h} />
            ))}
          </div>
        )}
      </section>

      {decided.length > 0 && (
        <section className="mt-10">
          <h2 className="mb-3 font-medium">Recently decided</h2>
          <div className="space-y-3">{decided.map((d) => d.node)}</div>
        </section>
      )}
    </div>
  );
}
