"use client";

import Link from "next/link";
import { Bot, SquarePen } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { cn } from "@/lib/utils";
import { AlertsBell } from "./alerts-bell";
import { ChatList } from "./chat-list";
import { CompanySwitcher } from "./company-switcher";
import { NavMenu } from "./nav-menu";
import { UserMenu } from "./user-menu";

export function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <div className="flex h-full flex-col bg-sidebar text-sidebar-foreground">
      <div className="flex items-center gap-2 px-4 pt-4 pb-3">
        <div className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground">
          <Bot className="size-4" />
        </div>
        <span className="font-semibold tracking-tight">LA Agent HQ</span>
        <AlertsBell onNavigate={onNavigate} />
      </div>
      <CompanySwitcher onNavigate={onNavigate} />

      <div className="px-3">
        <Link href="/" onClick={onNavigate} className={cn(buttonVariants({ variant: "outline" }), "w-full justify-start gap-2")}>
          <SquarePen /> New chat
          <kbd className="ml-auto hidden rounded border bg-muted px-1.5 font-mono text-[10px] text-muted-foreground sm:inline">
            Ctrl K
          </kbd>
        </Link>
      </div>

      <ScrollArea className="mt-2 min-h-0 flex-1 px-3">
        <NavMenu onNavigate={onNavigate} />

        <p className="mt-3 border-t border-sidebar-border px-2 pt-3 pb-1 text-xs font-medium text-muted-foreground">Chats</p>
        <div className="pb-3">
          <ChatList onNavigate={onNavigate} />
        </div>
      </ScrollArea>

      <div className="border-t border-sidebar-border p-2">
        <UserMenu />
      </div>
    </div>
  );
}
