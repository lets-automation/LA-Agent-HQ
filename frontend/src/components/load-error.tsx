"use client";

import { AlertTriangle, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";

/** A load failed: say so plainly (instead of an endless skeleton or a false "nothing here") and offer a retry. */
export function LoadError({ error, onRetry, what = "this", className }: { error: unknown; onRetry?: () => void; what?: string; className?: string }) {
  const message = error instanceof ApiError ? error.message : `Couldn't load ${what}. Check your connection.`;
  return (
    <div role="alert" className={cn("flex flex-wrap items-center gap-3 rounded-xl border border-destructive/30 bg-destructive/5 p-3 text-sm", className)}>
      <AlertTriangle className="size-4 shrink-0 text-destructive" aria-hidden />
      <span className="min-w-0 flex-1">{message}</span>
      {onRetry && (
        <Button size="sm" variant="outline" onClick={onRetry}>
          <RotateCcw /> Retry
        </Button>
      )}
    </div>
  );
}
