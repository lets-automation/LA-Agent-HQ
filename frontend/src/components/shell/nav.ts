import { Activity, BookOpen, Bot, Contact, Eye, KanbanSquare, Network, Repeat, Settings, ShieldCheck, Sparkles, Wallet } from "lucide-react";
import type { LucideIcon } from "lucide-react";

export type NavItem = { href: string; label: string; icon: LucideIcon; badgeKey?: "approvals" };
export type NavGroup = { id: string; label: string; items: NavItem[] };

/** Every page, by sub-category. The sidebar shows the quick links on top and the rest under "More". */
export const NAV_GROUPS: NavGroup[] = [
  {
    id: "work",
    label: "Work",
    items: [
      { href: "/agents", label: "Agents", icon: Bot },
      { href: "/tasks", label: "Tasks", icon: KanbanSquare },
      { href: "/approvals", label: "Approvals", icon: ShieldCheck, badgeKey: "approvals" },
      { href: "/activity", label: "Activity", icon: Activity },
    ],
  },
  {
    id: "automation",
    label: "Automation",
    items: [
      { href: "/routines", label: "Routines", icon: Repeat },
      { href: "/watchers", label: "Watchers", icon: Eye },
    ],
  },
  {
    id: "team",
    label: "Team & knowledge",
    items: [
      { href: "/org", label: "Org chart", icon: Network },
      { href: "/skills", label: "Skills", icon: Sparkles },
      { href: "/knowledge", label: "Knowledge", icon: BookOpen },
    ],
  },
  {
    id: "business",
    label: "Business",
    items: [
      { href: "/leads", label: "Leads", icon: Contact },
      { href: "/budget", label: "Budget", icon: Wallet },
    ],
  },
  { id: "admin", label: "Admin", items: [{ href: "/settings", label: "Settings", icon: Settings }] },
];

export const NAV: NavItem[] = NAV_GROUPS.flatMap((g) => g.items);

/** Quick links shown on top until the person pins their own (max MAX_QUICK). */
export const DEFAULT_QUICK = ["/agents", "/tasks", "/approvals", "/activity"];
export const MAX_QUICK = 6;

export function isActive(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(href + "/");
}

/** Page title for a pathname (top bar on mobile). */
export function titleFor(pathname: string): string {
  if (pathname === "/") return "Today";
  if (pathname.startsWith("/projects/")) return "Project";
  if (pathname.startsWith("/deliverables/")) return "Deliverable";
  return NAV.find((n) => isActive(pathname, n.href))?.label ?? "Chat";
}
