"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import useSWR, { useSWRConfig } from "swr";
import { CheckCircle2, Loader2, Microscope, OctagonX } from "lucide-react";
import { LoadError } from "@/components/load-error";
import { Skeleton } from "@/components/ui/skeleton";
import type { ResearchJobRow } from "@/lib/types";

const STEP: Record<ResearchJobRow["status"], string> = {
  planning: "Planning the angles…",
  researching: "Researching in parallel…",
  comparing: "Comparing the findings…",
  writing: "Writing the sourced report…",
  done: "Done: the report is below",
  failed: "Failed",
};

/** Live progress of a deep-research job in the chat. */
export function ResearchCard({ jobId }: { jobId: number }) {
  const { mutate } = useSWRConfig();
  const { data: job, error, mutate: reload } = useSWR<ResearchJobRow>(`/api/research/${jobId}`, {
    refreshInterval: (d) => (!d ? 15_000 : !["done", "failed"].includes(d.status) ? 3000 : 0), // failed load backs off
  });
  const wasLive = useRef<boolean | null>(null);
  useEffect(() => {
    if (!job) return;
    const live = !["done", "failed"].includes(job.status);
    if (wasLive.current && !live && job.conversation_id) void mutate(`/api/conversations/${job.conversation_id}`);
    wasLive.current = live;
  }, [job, mutate]);

  if (!job && error) return <LoadError error={error} what="this research" onRetry={() => void reload()} />;
  if (!job) return <Skeleton className="h-24 w-full rounded-2xl" />;
  const live = !["done", "failed"].includes(job.status);
  return (
    <div className="rounded-2xl border bg-card p-3 text-sm">
      <div className="flex items-start gap-3">
        <Microscope className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1">
          <span className="block text-xs text-muted-foreground">Deep research</span>
          <span className="block font-medium">{job.question}</span>
          <span className="mt-1 flex items-center gap-1.5 text-xs text-muted-foreground" role="status">
            {live && <Loader2 className="size-3 animate-spin" />} {STEP[job.status]}
            {job.error ? `: ${job.error}` : ""}
          </span>
        </span>
      </div>
      {job.angles.length > 0 && (
        <ul className="mt-2 space-y-1 border-t pt-2">
          {job.angles.map((a, i) => (
            <li key={i} className="flex items-center gap-2 text-xs">
              {a.status === "done" ? (
                <CheckCircle2 className="size-3.5" style={{ color: "var(--status-good)" }} />
              ) : a.status === "error" ? (
                <OctagonX className="size-3.5" style={{ color: "var(--status-critical)" }} />
              ) : (
                <Loader2 className="size-3.5 animate-spin text-muted-foreground" />
              )}
              <span className="truncate">{a.angle}</span>
            </li>
          ))}
        </ul>
      )}
      {job.deliverable_id && (
        <Link href={`/deliverables/${job.deliverable_id}`} className="mt-2 inline-block text-xs text-muted-foreground hover:underline">
          Open the report
        </Link>
      )}
    </div>
  );
}
