"use client";

import Link from "next/link";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";

/** Shown inside the app shell (sidebar stays) when a page crashes while rendering. */
export default function AppError({ error, retry }: { error: unknown; retry: () => void }) {
  const digest = error instanceof Error && "digest" in error ? String((error as Error & { digest?: string }).digest ?? "") : "";
  return (
    <div className="flex h-full flex-col items-center justify-center px-6 py-16 text-center" role="alert">
      <AlertTriangle className="size-8" style={{ color: "var(--status-warning)" }} aria-hidden />
      <h1 className="mt-4 text-xl font-semibold tracking-tight">This page ran into a problem</h1>
      <p className="mt-2 max-w-md text-sm text-muted-foreground">
        Your data is safe. Try again; if it keeps happening, go back to chat and tell us what you clicked.
        {digest ? ` (Reference: ${digest})` : ""}
      </p>
      <div className="mt-6 flex gap-2">
        <Button onClick={() => retry()}>
          <RotateCcw /> Try again
        </Button>
        <Link href="/" className={buttonVariants({ variant: "outline" })}>
          Go to chat
        </Link>
      </div>
    </div>
  );
}
