"use client";

import useSWR from "swr";
import { ShieldCheck } from "lucide-react";
import { HireReview } from "@/components/agents/hire-review";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api";
import type { Hire } from "@/lib/types";

export default function ApprovalsPage() {
  const { data: hires, error, isLoading } = useSWR<Hire[]>("/api/hires", { refreshInterval: 15_000 });
  const pending = (hires ?? []).filter((h) => h.status === "pending");
  const decided = (hires ?? []).filter((h) => h.status !== "pending").slice(0, 20);

  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-6 md:px-8 md:py-10">
      <h1 className="text-2xl font-semibold tracking-tight">Approvals</h1>
      <p className="text-sm text-muted-foreground">Hires and external actions (messages, posts, spending) wait here for the Board.</p>

      {error && <p className="mt-6 text-sm text-destructive">{error instanceof ApiError ? error.message : "Couldn't load approvals."}</p>}

      <section className="mt-6">
        <h2 className="mb-3 font-medium">Waiting for you</h2>
        {isLoading ? (
          <Skeleton className="h-40 w-full rounded-2xl" />
        ) : pending.length === 0 ? (
          <div className="flex flex-col items-center rounded-2xl border border-dashed px-6 py-12 text-center">
            <ShieldCheck className="size-6 text-muted-foreground" />
            <p className="mt-3 text-sm text-muted-foreground">Nothing to approve. Hire proposals and outgoing messages will show up here.</p>
          </div>
        ) : (
          <div className="space-y-3">
            {pending.map((h) => (
              <HireReview key={h.id} hire={h} />
            ))}
          </div>
        )}
      </section>

      {decided.length > 0 && (
        <section className="mt-10">
          <h2 className="mb-3 font-medium">Recently decided</h2>
          <div className="space-y-3">
            {decided.map((h) => (
              <HireReview key={h.id} hire={h} compact />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
