"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChevronRight, House, Pin, PinOff } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { useApprovalsSummary } from "@/hooks/use-agents";
import { useQuickLinks } from "@/hooks/use-quick-links";
import { cn } from "@/lib/utils";
import { isActive, MAX_QUICK, NAV, NAV_GROUPS, type NavItem } from "./nav";

/** Sidebar pages: a few quick links on top (the person picks them with the pin), everything else under "More". */
export function NavMenu({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const approvals = useApprovalsSummary().data?.total ?? 0;
  const { quick, pin, unpin, full } = useQuickLinks();
  const quickItems = quick.map((href) => NAV.find((n) => n.href === href)).filter((n): n is NavItem => !!n);
  const groups = NAV_GROUPS.map((g) => ({ ...g, items: g.items.filter((i) => !quick.includes(i.href)) })).filter((g) => g.items.length);
  const onMorePage = groups.some((g) => g.items.some((i) => isActive(pathname, i.href)));
  // null = follow the page (open while you're on one of its pages); a click decides from then on.
  const [moreOpen, setMoreOpen] = useState<boolean | null>(null);
  const open = moreOpen ?? onMorePage;
  const hiddenApprovals = !quick.includes("/approvals") && approvals > 0;

  function row(item: NavItem, pinned: boolean) {
    const active = isActive(pathname, item.href);
    const Icon = item.icon;
    return (
      <div
        key={item.href}
        className={cn(
          "group/nav flex items-center rounded-lg text-sm transition-colors",
          active ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground" : "hover:bg-sidebar-accent/60",
        )}
      >
        <Link href={item.href} onClick={onNavigate} aria-current={active ? "page" : undefined} className="flex min-w-0 flex-1 items-center gap-2.5 px-2 py-1.5">
          <Icon className="size-4 shrink-0" />
          <span className="truncate">{item.label}</span>
          {item.badgeKey === "approvals" && approvals > 0 && (
            <Badge variant="destructive" className="ml-auto h-5 min-w-5 px-1.5">
              {approvals}
            </Badge>
          )}
        </Link>
        {(pinned || !full) && (
          <button
            type="button"
            onClick={() => (pinned ? unpin(item.href) : pin(item.href))}
            aria-label={pinned ? `Remove ${item.label} from quick links` : `Add ${item.label} to quick links`}
            title={pinned ? "Remove from quick links" : `Add to quick links (max ${MAX_QUICK})`}
            className="mr-1 rounded-md p-1 text-muted-foreground opacity-100 hover:bg-background/60 hover:text-foreground md:opacity-0 md:group-hover/nav:opacity-100 md:group-focus-within/nav:opacity-100"
          >
            {pinned ? <PinOff className="size-3.5" /> : <Pin className="size-3.5" />}
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-0.5">
      <Link
        href="/"
        onClick={onNavigate}
        aria-current={pathname === "/" ? "page" : undefined}
        className={cn(
          "flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-sm transition-colors",
          pathname === "/" ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground" : "hover:bg-sidebar-accent/60",
        )}
      >
        <House className="size-4 shrink-0" /> Today
      </Link>
      <nav aria-label="Quick links" className="flex flex-col gap-0.5">
        {quickItems.map((item) => row(item, true))}
        {quickItems.length === 0 && <p className="px-2 py-1 text-xs text-muted-foreground">Pin pages from More to keep them here.</p>}
      </nav>

      {groups.length > 0 && (
        <>
          <button
            type="button"
            onClick={() => setMoreOpen(!open)}
            aria-expanded={open}
            aria-controls="nav-more"
            className="flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-sidebar-accent/60 hover:text-foreground"
          >
            <ChevronRight className={cn("size-4 transition-transform", open && "rotate-90")} />
            More
            {hiddenApprovals && !open && (
              <Badge variant="destructive" className="ml-auto h-5 min-w-5 px-1.5" aria-label={`${approvals} waiting for approval`}>
                {approvals}
              </Badge>
            )}
          </button>
          {open && (
            <nav id="nav-more" aria-label="More pages" className="ml-3 flex flex-col gap-2 border-l border-sidebar-border pt-1 pb-1 pl-2">
              {groups.map((g) => (
                <div key={g.id}>
                  <p className="px-2 pb-0.5 text-[11px] font-medium tracking-wide text-muted-foreground uppercase">{g.label}</p>
                  <div className="flex flex-col gap-0.5">{g.items.map((item) => row(item, false))}</div>
                </div>
              ))}
            </nav>
          )}
        </>
      )}
    </div>
  );
}
