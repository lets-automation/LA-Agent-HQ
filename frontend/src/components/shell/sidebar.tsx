"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Bot, SquarePen } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useApprovalsSummary } from "@/hooks/use-agents";
import { cn } from "@/lib/utils";
import { AlertsBell } from "./alerts-bell";
import { ChatList } from "./chat-list";
import { CompanySwitcher } from "./company-switcher";
import { NAV } from "./nav";
import { UserMenu } from "./user-menu";

export function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const approvals = useApprovalsSummary().data?.total ?? 0;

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

      <ScrollArea className="mt-3 min-h-0 flex-1 px-3">
        <p className="px-2 pb-1 text-xs font-medium text-muted-foreground">Company</p>
        <nav className="flex flex-col gap-0.5">
          {NAV.map((item) => {
            const active = pathname === item.href || pathname.startsWith(item.href + "/");
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={onNavigate}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center gap-2.5 rounded-lg px-2 py-2 text-sm transition-colors",
                  active ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground" : "hover:bg-sidebar-accent/60",
                )}
              >
                <Icon className="size-4" />
                {item.label}
                {item.badgeKey === "approvals" && approvals > 0 && (
                  <Badge variant="destructive" className="ml-auto h-5 min-w-5 px-1.5">
                    {approvals}
                  </Badge>
                )}
              </Link>
            );
          })}
        </nav>

        <p className="mt-4 px-2 pb-1 text-xs font-medium text-muted-foreground">Chats</p>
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
