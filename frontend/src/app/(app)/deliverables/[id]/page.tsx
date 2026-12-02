"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import Link from "next/link";
import { useParams } from "next/navigation";
import useSWR from "swr";
import { ArrowLeft, Download, ExternalLink } from "lucide-react";
import { Markdown } from "@/components/chat/markdown";
import { SlidesPreview } from "@/components/tasks/slides-preview";
import { buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ApiError } from "@/lib/api";
import { ago, downloadFormat } from "@/lib/format";
import type { Deliverable } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Minimal CSV parse for previews (quoted fields supported). */
function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]!;
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (ch === '"') quoted = false;
      else cell += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === ",") {
      row.push(cell);
      cell = "";
    } else if (ch === "\n" || ch === "\r") {
      if (ch === "\r" && text[i + 1] === "\n") i++;
      row.push(cell);
      if (row.some((c) => c !== "")) rows.push(row);
      row = [];
      cell = "";
    } else cell += ch;
  }
  row.push(cell);
  if (row.some((c) => c !== "")) rows.push(row);
  return rows;
}

export default function DeliverablePage() {
  const { id } = useParams<{ id: string }>();
  const { data: d, error } = useSWR<Deliverable>(`/api/deliverables/${id}`);
  usePageTitle(d?.title ?? "Deliverable");

  if (error) return <p className="p-8 text-sm text-muted-foreground">{error instanceof ApiError ? error.message : "Couldn't load this deliverable."}</p>;
  if (!d) {
    return (
      <div className="mx-auto max-w-4xl space-y-4 px-4 py-10 md:px-8">
        <Skeleton className="h-8 w-96" />
        <Skeleton className="h-96 w-full rounded-2xl" />
      </div>
    );
  }
  const rows = d.kind === "dataset" ? parseCsv(d.content ?? "") : [];

  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-6 md:px-8 md:py-10">
      {d.task_id ? (
        <Link href={`/tasks/${d.task_id}`} className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" /> Task #{d.task_id}
        </Link>
      ) : (
        <Link href="/tasks" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" /> Tasks
        </Link>
      )}
      <div className="mt-4 flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <h1 className="text-2xl font-semibold tracking-tight">{d.title}</h1>
          <p className="text-sm text-muted-foreground">
            {d.agent_avatar} {d.agent_name ?? "Unknown agent"} · {ago(d.created_at)}
          </p>
        </div>
        {d.kind === "link" ? (
          <a href={d.content} target="_blank" rel="noopener noreferrer" className={buttonVariants({ variant: "outline" })}>
            <ExternalLink /> Open link
          </a>
        ) : (
          <div className="flex gap-2">
            <a href={`/api/deliverables/${d.id}/download?format=${downloadFormat(d.kind).format}`} className={buttonVariants()}>
              <Download /> {downloadFormat(d.kind).label}
            </a>
            {d.kind === "markdown" && (
              <a href={`/api/deliverables/${d.id}/download?format=proposal`} className={buttonVariants({ variant: "outline" })} title="Word with the Lets Automation letterhead">
                <Download /> Proposal
              </a>
            )}
            {d.kind !== "slides" && <a href={`/api/deliverables/${d.id}/download?format=${d.kind === "dataset" ? "csv" : "md"}`} className={cn(buttonVariants({ variant: "outline" }))}>
              {d.kind === "dataset" ? "CSV" : "Markdown"}
            </a>}
          </div>
        )}
      </div>

      <article className="mt-6 rounded-2xl border p-5 md:p-8">
        {d.kind === "dataset" && rows.length > 0 ? (
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  {rows[0]!.map((h, i) => (
                    <TableHead key={i}>{h}</TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.slice(1).map((r, i) => (
                  <TableRow key={i}>
                    {r.map((c, j) => (
                      <TableCell key={j}>{c}</TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        ) : d.kind === "slides" ? (
          <SlidesPreview content={d.content} />
        ) : d.kind === "link" ? (
          <p className="break-all text-sm">{d.content}</p>
        ) : (
          <Markdown>{d.content ?? ""}</Markdown>
        )}
      </article>
    </div>
  );
}
