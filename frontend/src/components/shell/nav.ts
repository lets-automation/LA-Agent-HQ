import { Activity, BookOpen, Bot, Contact, KanbanSquare, Network, Settings, ShieldCheck, Wallet } from "lucide-react";
import type { LucideIcon } from "lucide-react";

export type NavItem = { href: string; label: string; icon: LucideIcon; badgeKey?: "approvals" };

export const NAV: NavItem[] = [
  { href: "/agents", label: "Agents", icon: Bot },
  { href: "/org", label: "Org chart", icon: Network },
  { href: "/tasks", label: "Tasks", icon: KanbanSquare },
  { href: "/leads", label: "Leads", icon: Contact },
  { href: "/approvals", label: "Approvals", icon: ShieldCheck, badgeKey: "approvals" },
  { href: "/activity", label: "Activity", icon: Activity },
  { href: "/knowledge", label: "Knowledge", icon: BookOpen },
  { href: "/budget", label: "Budget", icon: Wallet },
  { href: "/settings", label: "Settings", icon: Settings },
];

/** Page title for a pathname (top bar on mobile). */
export function titleFor(pathname: string): string {
  return NAV.find((n) => pathname === n.href || pathname.startsWith(n.href + "/"))?.label ?? "Chat";
}
