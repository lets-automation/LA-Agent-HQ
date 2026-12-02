"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import useSWR, { useSWRConfig } from "swr";
import {
  Archive,
  ArchiveRestore,
  ChevronRight,
  FolderInput,
  FolderMinus,
  FolderPlus,
  MessageSquare,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  Plus,
  Search,
  Settings2,
  SquarePen,
  Trash2,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { PROJECT_COLORS, ProjectDialog } from "@/components/chat/project-dialog";
import { ConfirmButton } from "@/components/confirm-button";
import { LoadError } from "@/components/load-error";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useChats } from "@/hooks/use-chats";
import { useProjects } from "@/hooks/use-projects";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { ChatProject, Conversation } from "@/lib/types";
import { cn } from "@/lib/utils";

const OPEN_KEY = "hq:open-projects";

function errText(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

function SectionLabel({ children, action }: { children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className="mt-3 flex items-center justify-between px-2 pb-1 first:mt-0">
      <p className="text-xs font-medium text-muted-foreground">{children}</p>
      {action}
    </div>
  );
}

/** Sidebar chats: search, pinned chats, projects (folders with instructions), recent chats, archive. */
export function ChatList({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const router = useRouter();
  const { data: chats, error: chatsError, isLoading, mutate } = useChats();
  const { data: projects, mutate: refreshProjects } = useProjects();
  const { mutate: mutateKey } = useSWRConfig();
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const { data: results, error: searchError } = useSWR<Conversation[]>(debounced ? `/api/conversations?q=${encodeURIComponent(debounced)}` : null);
  // Which projects are expanded (remembered on this device). The list renders only after data loads, so no hydration mismatch.
  const [open, setOpen] = useState<Record<number, boolean>>(() => {
    if (typeof window === "undefined") return {};
    try {
      return JSON.parse(localStorage.getItem(OPEN_KEY) ?? "{}");
    } catch {
      return {};
    }
  });
  const [renaming, setRenaming] = useState<Conversation | null>(null);
  const [title, setTitle] = useState("");
  const [deleting, setDeleting] = useState<Conversation | null>(null);
  const [editingProject, setEditingProject] = useState<ChatProject | "new" | null>(null);
  const [moveAfterCreate, setMoveAfterCreate] = useState<Conversation | null>(null);
  const [deletingProject, setDeletingProject] = useState<ChatProject | null>(null);
  const [showArchived, setShowArchived] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 250);
    return () => clearTimeout(t);
  }, [query]);

  function toggle(id: number, value?: boolean) {
    setOpen((cur) => {
      const next = { ...cur, [id]: value ?? !cur[id] };
      localStorage.setItem(OPEN_KEY, JSON.stringify(next));
      return next;
    });
  }

  async function refreshAll() {
    await Promise.all([mutate(), refreshProjects()]);
  }

  async function patchChat(c: Conversation, body: Partial<Pick<Conversation, "title" | "project_id" | "pinned" | "archived">>, ok?: string) {
    try {
      await api(`/api/conversations/${c.id}`, { method: "PATCH", body: JSON.stringify(body) });
      if (ok) toast.success(ok);
      await Promise.all([refreshAll(), mutateKey(`/api/conversations/${c.id}`)]);
    } catch (err) {
      toast.error(errText(err, "Couldn't update the chat."));
    }
  }

  async function rename() {
    if (!renaming || !title.trim()) return;
    await patchChat(renaming, { title: title.trim() });
    setRenaming(null);
  }

  async function remove() {
    if (!deleting) return;
    const id = deleting.id;
    try {
      await api(`/api/conversations/${id}`, { method: "DELETE" });
      setDeleting(null);
      await refreshAll();
      if (pathname === `/c/${id}`) router.push("/");
    } catch (err) {
      toast.error(errText(err, "Couldn't delete the chat."));
    }
  }

  async function removeProject(withChats: boolean) {
    if (!deletingProject) return;
    const p = deletingProject;
    try {
      await api(`/api/projects/${p.id}${withChats ? "?delete_chats=true" : ""}`, { method: "DELETE" });
      setDeletingProject(null);
      toast.success(withChats ? `Deleted “${p.name}” and its chats` : `Deleted “${p.name}”; its chats moved to Recent`);
      await refreshAll();
      if (pathname === `/projects/${p.id}`) router.push("/");
    } catch (err) {
      toast.error(errText(err, "Couldn't delete the project."));
    }
  }

  const renderRow = (c: Conversation, inProject?: boolean) => {
    const active = pathname === `/c/${c.id}`;
    return (
      <div
        key={c.id}
        className={cn(
          "group relative flex items-center rounded-lg text-sm transition-colors",
          inProject && "ml-3",
          active ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground" : "hover:bg-sidebar-accent/60",
        )}
      >
        <Link href={`/c/${c.id}`} onClick={onNavigate} className="flex min-w-0 flex-1 items-center gap-2 px-2 py-1.5" title={c.title}>
          {c.pinned && !inProject && <Pin className="size-3 shrink-0 text-muted-foreground" aria-label="Pinned" />}
          {c.agent_name !== "Chief" && <span aria-hidden>{c.agent_avatar}</span>}
          <span className="truncate">{c.title}</span>
        </Link>
        <DropdownMenu>
          <DropdownMenuTrigger
            aria-label={`Options for ${c.title}`}
            className="mr-1 rounded-md p-1 text-muted-foreground opacity-100 hover:bg-background/60 hover:text-foreground md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100 data-popup-open:opacity-100"
          >
            <MoreHorizontal className="size-4" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-52">
            <DropdownMenuItem
              onClick={() => {
                setTitle(c.title);
                setRenaming(c);
              }}
            >
              <Pencil /> Rename
            </DropdownMenuItem>
            <DropdownMenuItem onClick={() => void patchChat(c, { pinned: !c.pinned }, c.pinned ? "Unpinned" : "Pinned")}>
              {c.pinned ? <PinOff /> : <Pin />} {c.pinned ? "Unpin" : "Pin"}
            </DropdownMenuItem>
            <DropdownMenuSub>
              <DropdownMenuSubTrigger>
                <FolderInput /> Move to project
              </DropdownMenuSubTrigger>
              <DropdownMenuSubContent className="w-52">
                {(projects ?? [])
                  .filter((p) => p.id !== c.project_id)
                  .map((p) => (
                    <DropdownMenuItem key={p.id} onClick={() => void patchChat(c, { project_id: p.id }, `Moved to “${p.name}”`)}>
                      <span aria-hidden>{p.emoji}</span> <span className="truncate">{p.name}</span>
                    </DropdownMenuItem>
                  ))}
                {(projects ?? []).some((p) => p.id !== c.project_id) && <DropdownMenuSeparator />}
                <DropdownMenuItem
                  onClick={() => {
                    setMoveAfterCreate(c);
                    setEditingProject("new");
                  }}
                >
                  <FolderPlus /> New project…
                </DropdownMenuItem>
              </DropdownMenuSubContent>
            </DropdownMenuSub>
            {c.project_id && (
              <DropdownMenuItem onClick={() => void patchChat(c, { project_id: null }, "Removed from the project")}>
                <FolderMinus /> Remove from project
              </DropdownMenuItem>
            )}
            <DropdownMenuItem onClick={() => void patchChat(c, { archived: true }, "Archived")}>
              <Archive /> Archive
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="destructive" onClick={() => setDeleting(c)}>
              <Trash2 /> Delete
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    );
  };

  if (isLoading) {
    return (
      <div className="space-y-1.5 px-2">
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} className="h-7 w-full" />
        ))}
      </div>
    );
  }

  if (chatsError && !chats) {
    // Never show "No chats yet" when the list just failed to load: that looks like every chat was lost.
    return <LoadError className="mx-1 text-xs" error={chatsError} what="your chats" onRetry={() => void mutate()} />;
  }

  const all = chats ?? [];
  const pinned = all.filter((c) => c.pinned);
  const recent = all.filter((c) => !c.pinned && !c.project_id);
  const byProject = (id: number) => all.filter((c) => c.project_id === id && !c.pinned);

  return (
    <>
      <div className="relative mb-2 px-1">
        <Search className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search chats" aria-label="Search chats" className="h-8 pr-7 pl-7 text-sm" />
        {query && (
          <button type="button" aria-label="Clear search" className="absolute top-1/2 right-2.5 -translate-y-1/2 text-muted-foreground hover:text-foreground" onClick={() => setQuery("")}>
            <X className="size-3.5" />
          </button>
        )}
      </div>

      {debounced ? (
        <div className="flex flex-col gap-0.5" aria-label="Search results">
          {searchError && !results ? (
            <LoadError className="mx-1 text-xs" error={searchError} what="search results" />
          ) : !results ? (
            <Skeleton className="mx-2 h-7" />
          ) : results.length === 0 ? (
            <p className="px-2 py-2 text-sm text-muted-foreground">No chats match “{debounced}”.</p>
          ) : (
            results.map((c) => renderRow(c))
          )}
        </div>
      ) : (
        <>
          {pinned.length > 0 && (
            <>
              <SectionLabel>Pinned</SectionLabel>
              <div className="flex flex-col gap-0.5">
                {pinned.map((c) => renderRow(c))}
              </div>
            </>
          )}

          <SectionLabel
            action={
              <button type="button" aria-label="New project" title="New project" className="rounded p-0.5 text-muted-foreground hover:bg-sidebar-accent hover:text-foreground" onClick={() => setEditingProject("new")}>
                <Plus className="size-3.5" />
              </button>
            }
          >
            Projects
          </SectionLabel>
          {(projects ?? []).length === 0 ? (
            <button type="button" onClick={() => setEditingProject("new")} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-sm text-muted-foreground hover:bg-sidebar-accent/60">
              <FolderPlus className="size-4" /> New project
            </button>
          ) : (
            <div className="flex flex-col gap-0.5" aria-label="Projects">
              {(projects ?? []).map((p) => {
                const isOpen = open[p.id] ?? false;
                const items = byProject(p.id);
                return (
                  <div key={p.id}>
                    <div className={cn("group flex items-center rounded-lg text-sm hover:bg-sidebar-accent/60", pathname === `/projects/${p.id}` && "bg-sidebar-accent font-medium")}>
                      <button type="button" aria-label={`${isOpen ? "Collapse" : "Expand"} ${p.name}`} aria-expanded={isOpen} className="p-1.5 pr-0.5 text-muted-foreground" onClick={() => toggle(p.id)}>
                        <ChevronRight className={cn("size-3.5 transition-transform", isOpen && "rotate-90")} />
                      </button>
                      <Link href={`/projects/${p.id}`} onClick={onNavigate} className="flex min-w-0 flex-1 items-center gap-1.5 py-1.5 pr-1" title={p.name}>
                        <span aria-hidden>{p.emoji}</span>
                        <span className="truncate">{p.name}</span>
                        {p.color && <span className="size-1.5 shrink-0 rounded-full" style={{ background: PROJECT_COLORS[p.color].value }} aria-hidden />}
                        {p.chats > 0 && <span className="ml-auto text-xs text-muted-foreground tabular-nums">{p.chats}</span>}
                      </Link>
                      <DropdownMenu>
                        <DropdownMenuTrigger
                          aria-label={`Options for project ${p.name}`}
                          className="mr-1 rounded-md p-1 text-muted-foreground opacity-100 hover:bg-background/60 hover:text-foreground md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100 data-popup-open:opacity-100"
                        >
                          <MoreHorizontal className="size-4" />
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="w-48">
                          <DropdownMenuItem
                            onClick={() => {
                              onNavigate?.();
                              router.push(`/?project=${p.id}`);
                            }}
                          >
                            <SquarePen /> New chat here
                          </DropdownMenuItem>
                          <DropdownMenuItem onClick={() => setEditingProject(p)}>
                            <Settings2 /> Edit project
                          </DropdownMenuItem>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem variant="destructive" onClick={() => setDeletingProject(p)}>
                            <Trash2 /> Delete project
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </div>
                    {isOpen && (
                      <div className="flex flex-col gap-0.5">
                        {items.length === 0 ? (
                          <p className="ml-7 py-1 text-xs text-muted-foreground">No chats yet</p>
                        ) : (
                          items.map((c) => renderRow(c, true))
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          <SectionLabel>Recent</SectionLabel>
          {recent.length === 0 ? (
            <div className="flex items-center gap-2 rounded-lg px-2 py-2 text-sm text-muted-foreground">
              <MessageSquare className="size-4" /> No chats yet
            </div>
          ) : (
            <div className="flex flex-col gap-0.5">
              {recent.map((c) => renderRow(c))}
            </div>
          )}

          <button type="button" onClick={() => setShowArchived(true)} className="mt-2 flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-muted-foreground hover:bg-sidebar-accent/60">
            <Archive className="size-3.5" /> Archived chats
          </button>
        </>
      )}

      <ProjectDialog
        open={editingProject !== null}
        project={editingProject === "new" ? null : editingProject}
        onClose={() => {
          setEditingProject(null);
          setMoveAfterCreate(null);
        }}
        onSaved={(p) => {
          const move = moveAfterCreate;
          setEditingProject(null);
          setMoveAfterCreate(null);
          toggle(p.id, true);
          if (move) void patchChat(move, { project_id: p.id }, `Moved to “${p.name}”`);
          else void refreshAll();
        }}
      />

      <ArchivedDialog open={showArchived} onClose={() => setShowArchived(false)} onChanged={() => void refreshAll()} onNavigate={onNavigate} />

      <Dialog open={renaming !== null} onOpenChange={(o) => !o && setRenaming(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Rename chat</DialogTitle>
          </DialogHeader>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void rename();
            }}
            className="flex flex-col gap-4"
          >
            <Input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} autoFocus aria-label="Chat title" />
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setRenaming(null)}>
                Cancel
              </Button>
              <Button type="submit" disabled={!title.trim()}>
                Save
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <AlertDialog open={deleting !== null} onOpenChange={(o) => !o && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete this chat?</AlertDialogTitle>
            <AlertDialogDescription>&ldquo;{deleting?.title}&rdquo; and its messages will be removed. This can&rsquo;t be undone. Archive it instead to hide it but keep it.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => void remove()}>
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={deletingProject !== null} onOpenChange={(o) => !o && setDeletingProject(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete the project “{deletingProject?.name}”?</AlertDialogTitle>
            <AlertDialogDescription>
              Its instructions are removed. Choose what happens to its {deletingProject?.chats ?? 0} chat{deletingProject?.chats === 1 ? "" : "s"}: keep them (they move to Recent) or delete them too. Deleting chats can&rsquo;t be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <Button variant="outline" onClick={() => void removeProject(false)}>
              Keep chats
            </Button>
            <AlertDialogAction variant="destructive" onClick={() => void removeProject(true)}>
              Delete chats too
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

function ArchivedDialog({ open, onClose, onChanged, onNavigate }: { open: boolean; onClose: () => void; onChanged: () => void; onNavigate?: () => void }) {
  const { data, mutate } = useSWR<Conversation[]>(open ? "/api/conversations?archived=true" : null);
  async function act(fn: () => Promise<unknown>, ok: string) {
    try {
      await fn();
      toast.success(ok);
      await mutate();
      onChanged();
    } catch (err) {
      toast.error(errText(err, "Something went wrong."));
    }
  }
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Archived chats</DialogTitle>
          <DialogDescription>Hidden from the sidebar but kept. Restore one to bring it back.</DialogDescription>
        </DialogHeader>
        {!data ? (
          <Skeleton className="h-24 w-full" />
        ) : data.length === 0 ? (
          <p className="py-6 text-center text-sm text-muted-foreground">No archived chats.</p>
        ) : (
          <ul className="max-h-96 divide-y overflow-y-auto rounded-lg border" aria-label="Archived chats">
            {data.map((c) => (
              <li key={c.id} className="flex items-center gap-2 p-2 text-sm">
                <Link
                  href={`/c/${c.id}`}
                  className="min-w-0 flex-1 truncate hover:underline"
                  onClick={() => {
                    onClose();
                    onNavigate?.();
                  }}
                >
                  {c.agent_name !== "Chief" && <span aria-hidden>{c.agent_avatar} </span>}
                  {c.title}
                  <span className="ml-2 text-xs text-muted-foreground">{ago(c.updated_at)}</span>
                </Link>
                <Button size="sm" variant="ghost" aria-label={`Restore ${c.title}`} onClick={() => void act(() => api(`/api/conversations/${c.id}`, { method: "PATCH", body: JSON.stringify({ archived: false }) }), "Restored")}>
                  <ArchiveRestore /> Restore
                </Button>
                <ConfirmButton size="icon-sm" variant="ghost" aria-label={`Delete ${c.title}`} title={`Delete “${c.title}” for good?`} description="Its messages go too. This can’t be undone." onConfirm={() => act(() => api(`/api/conversations/${c.id}`, { method: "DELETE" }), "Deleted")}>
                  <Trash2 />
                </ConfirmButton>
              </li>
            ))}
          </ul>
        )}
      </DialogContent>
    </Dialog>
  );
}
