"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { MessageSquare, MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import { toast } from "sonner";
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
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useChats } from "@/hooks/use-chats";
import { api, ApiError } from "@/lib/api";
import type { Conversation } from "@/lib/types";
import { cn } from "@/lib/utils";

export function ChatList({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const router = useRouter();
  const { data: chats, isLoading, mutate } = useChats();
  const [renaming, setRenaming] = useState<Conversation | null>(null);
  const [title, setTitle] = useState("");
  const [deleting, setDeleting] = useState<Conversation | null>(null);

  async function rename() {
    if (!renaming || !title.trim()) return;
    try {
      await api(`/api/conversations/${renaming.id}`, { method: "PATCH", body: JSON.stringify({ title: title.trim() }) });
      await mutate();
      setRenaming(null);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't rename the chat.");
    }
  }

  async function remove() {
    if (!deleting) return;
    const id = deleting.id;
    try {
      await api(`/api/conversations/${id}`, { method: "DELETE" });
      setDeleting(null);
      await mutate();
      if (pathname === `/c/${id}`) router.push("/");
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't delete the chat.");
    }
  }

  if (isLoading) {
    return (
      <div className="space-y-1.5 px-2">
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} className="h-7 w-full" />
        ))}
      </div>
    );
  }
  if (!chats?.length) {
    return (
      <div className="flex items-center gap-2 rounded-lg px-2 py-2 text-sm text-muted-foreground">
        <MessageSquare className="size-4" /> No chats yet
      </div>
    );
  }

  return (
    <>
      <div className="flex flex-col gap-0.5">
        {chats.map((c) => {
          const active = pathname === `/c/${c.id}`;
          return (
            <div
              key={c.id}
              className={cn(
                "group relative flex items-center rounded-lg text-sm transition-colors",
                active ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground" : "hover:bg-sidebar-accent/60",
              )}
            >
              <Link href={`/c/${c.id}`} onClick={onNavigate} className="flex min-w-0 flex-1 items-center gap-2 px-2 py-1.5" title={c.title}>
                {c.agent_name !== "Chief" && <span aria-hidden>{c.agent_avatar}</span>}
                <span className="truncate">{c.title}</span>
              </Link>
              <DropdownMenu>
                <DropdownMenuTrigger
                  aria-label={`Options for ${c.title}`}
                  className="mr-1 rounded-md p-1 text-muted-foreground opacity-100 hover:bg-background/60 hover:text-foreground md:opacity-0 md:group-hover:opacity-100 data-popup-open:opacity-100"
                >
                  <MoreHorizontal className="size-4" />
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-40">
                  <DropdownMenuItem
                    onClick={() => {
                      setTitle(c.title);
                      setRenaming(c);
                    }}
                  >
                    <Pencil /> Rename
                  </DropdownMenuItem>
                  <DropdownMenuItem variant="destructive" onClick={() => setDeleting(c)}>
                    <Trash2 /> Delete
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          );
        })}
      </div>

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
            <AlertDialogDescription>&ldquo;{deleting?.title}&rdquo; and its messages will be removed. This can&rsquo;t be undone.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => void remove()}>
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
