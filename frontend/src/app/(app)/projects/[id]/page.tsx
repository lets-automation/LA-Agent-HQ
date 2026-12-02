"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import useSWR, { useSWRConfig } from "swr";
import { Archive, MessageSquare, Pin, Settings2, SquarePen } from "lucide-react";
import { PROJECT_COLORS, ProjectDialog } from "@/components/chat/project-dialog";
import { EmptyState } from "@/components/empty-state";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { ChatProjectDetail } from "@/lib/types";

/** One chat project: its instructions, default agent and chats. */
export default function ProjectPage() {
  const { id } = useParams<{ id: string }>();
  const { mutate: mutateGlobal } = useSWRConfig();
  const [archived, setArchived] = useState(false);
  const { data: p, error, mutate } = useSWR<ChatProjectDetail>(`/api/projects/${id}${archived ? "?archived=true" : ""}`);
  usePageTitle(p?.name ?? "Project");
  const [editing, setEditing] = useState(false);

  if (error) {
    return (
      <div className="mx-auto max-w-3xl p-8">
        <p className="text-sm text-destructive">{error instanceof ApiError ? error.message : "Couldn't load the project."}</p>
        <Link href="/" className="mt-3 inline-block text-sm underline">
          Back to chat
        </Link>
      </div>
    );
  }
  if (!p) return <Skeleton className="m-8 h-64 max-w-3xl rounded-2xl" />;

  return (
    <div className="mx-auto w-full max-w-3xl space-y-6 px-4 py-6 md:px-8 md:py-10">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight">
            <span aria-hidden>{p.emoji}</span>
            <span className="truncate">{p.name}</span>
            {p.color && <span className="size-2.5 rounded-full" style={{ background: PROJECT_COLORS[p.color].value }} aria-label={`${PROJECT_COLORS[p.color].label} project`} />}
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {p.chats} chat{p.chats === 1 ? "" : "s"} · new chats go to {p.default_agent_name ?? "the Chief"}
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => setEditing(true)}>
            <Settings2 /> Edit
          </Button>
          <Link href={`/?project=${p.id}`} className={buttonVariants()}>
            <SquarePen /> New chat
          </Link>
        </div>
      </div>

      <section className="rounded-2xl border p-4">
        <p className="text-xs font-medium text-muted-foreground">Instructions for every chat in this project</p>
        {p.instructions ? (
          <p className="mt-2 text-sm whitespace-pre-wrap">{p.instructions}</p>
        ) : (
          <p className="mt-2 text-sm text-muted-foreground">
            None yet.{" "}
            <button type="button" className="underline" onClick={() => setEditing(true)}>
              Add instructions
            </button>{" "}
            like the audience, language, tone or rules the agent should follow here.
          </p>
        )}
      </section>

      <section>
        <div className="mb-2 flex items-center justify-between">
          <h2 className="font-medium">{archived ? "Archived chats" : "Chats"}</h2>
          <Button size="sm" variant="ghost" aria-pressed={archived} onClick={() => setArchived((v) => !v)}>
            <Archive /> {archived ? "Show active" : "Show archived"}
          </Button>
        </div>
        {p.conversations.length === 0 ? (
          <EmptyState icon={MessageSquare} title={archived ? "No archived chats" : "No chats yet"} description={archived ? "Archived chats of this project show up here." : "Start a chat here, or move an existing one in from its ⋯ menu in the sidebar."} />
        ) : (
          <ul className="divide-y rounded-xl border" aria-label={`Chats in ${p.name}`}>
            {p.conversations.map((c) => (
              <li key={c.id}>
                <Link href={`/c/${c.id}`} className="flex items-center gap-3 p-3 text-sm hover:bg-muted/40">
                  <span aria-hidden>{c.agent_avatar}</span>
                  <span className="min-w-0 flex-1 truncate font-medium">{c.title}</span>
                  {c.pinned && <Pin className="size-3.5 text-muted-foreground" aria-label="Pinned" />}
                  <span className="text-xs text-muted-foreground">
                    {c.agent_name} · {ago(c.updated_at)}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>

      <ProjectDialog
        open={editing}
        project={p}
        onClose={() => setEditing(false)}
        onSaved={() => {
          setEditing(false);
          void mutate();
          void mutateGlobal("/api/projects");
        }}
      />
    </div>
  );
}
