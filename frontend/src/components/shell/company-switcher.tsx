"use client";

import { useRouter } from "next/navigation";
import useSWR, { mutate } from "swr";
import { Building2, Check, ChevronsUpDown, Settings2 } from "lucide-react";
import { toast } from "sonner";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import type { CompanyRow } from "@/lib/types";

/** Sidebar: which company (AI office) you're working in. Hidden until there is more than one. */
export function CompanySwitcher({ onNavigate }: { onNavigate?: () => void }) {
  const me = useMe();
  const router = useRouter();
  const { data } = useSWR<CompanyRow[]>("/api/companies");
  if (!data || data.length < 2) return null;
  const current = data.find((c) => c.current) ?? data[0];

  async function switchTo(c: CompanyRow) {
    if (c.current) return;
    try {
      await api("/api/companies/switch", { method: "POST", body: JSON.stringify({ company_id: c.id }) });
      await mutate(() => true, undefined, { revalidate: true }); // every list reloads for the new company
      router.push("/");
      onNavigate?.();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't switch company.");
    }
  }

  return (
    <div className="px-3 pb-2">
      <DropdownMenu>
        <DropdownMenuTrigger className="flex w-full items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-sm outline-none hover:bg-sidebar-accent focus-visible:ring-2 focus-visible:ring-ring">
          <Building2 className="size-4 shrink-0 text-muted-foreground" />
          <span className="min-w-0 flex-1 truncate font-medium">{current.name}</span>
          {!current.primary && <span className="rounded bg-muted px-1.5 text-[10px] text-muted-foreground">client</span>}
          <ChevronsUpDown className="size-3.5 text-muted-foreground" />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-64">
          <DropdownMenuGroup>
            <DropdownMenuLabel>Companies</DropdownMenuLabel>
            {data.map((c) => (
              <DropdownMenuItem key={c.id} onClick={() => void switchTo(c)}>
                <span className="min-w-0 flex-1 truncate">{c.name}</span>
                <span className="text-xs text-muted-foreground">{c.primary ? "yours" : `${c.agents} agents`}</span>
                {c.current && <Check className="size-4" />}
              </DropdownMenuItem>
            ))}
          </DropdownMenuGroup>
          {me.role === "admin" && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                onClick={() => {
                  router.push("/settings#companies");
                  onNavigate?.();
                }}
              >
                <Settings2 className="size-4" /> Manage companies
              </DropdownMenuItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
