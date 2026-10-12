"use client";

import useSWR from "swr";
import { CirclePause } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import type { Company } from "@/lib/types";

/** Shown on every page while the company-wide kill switch is on. */
export function PausedBanner() {
  const me = useMe();
  const { data: company, mutate } = useSWR<Company>("/api/company", { refreshInterval: 30_000 });
  if (!company?.paused) return null;
  return (
    <div role="status" className="flex flex-wrap items-center gap-2 border-b bg-destructive/10 px-4 py-2 text-sm">
      <CirclePause className="size-4 shrink-0" style={{ color: "var(--status-critical)" }} />
      <span className="font-medium">The company is paused.</span>
      <span className="text-muted-foreground">No agent works or makes AI calls until it is resumed.</span>
      {me.role === "admin" && (
        <Button
          size="sm"
          variant="outline"
          className="ml-auto"
          onClick={async () => {
            try {
              await mutate(await api<Company>("/api/company", { method: "PATCH", body: JSON.stringify({ paused: false }) }), { revalidate: false });
              toast.success("Company resumed.");
            } catch (err) {
              toast.error(err instanceof ApiError ? err.message : "Couldn't resume.");
            }
          }}
        >
          Resume
        </Button>
      )}
    </div>
  );
}
