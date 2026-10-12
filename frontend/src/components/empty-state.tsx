import type { LucideIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";

/** Page header + friendly empty state for sections that aren't built yet / have no data. */
export function EmptyState({
  icon: Icon,
  title,
  description,
  phase,
}: {
  icon: LucideIcon;
  title: string;
  description: string;
  phase?: string;
}) {
  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col px-4 py-6 md:px-8 md:py-10">
      <h1 className="hidden text-2xl font-semibold tracking-tight md:block">{title}</h1>
      <div className="mt-6 flex flex-col items-center justify-center rounded-2xl border border-dashed px-6 py-16 text-center">
        <div className="flex size-12 items-center justify-center rounded-xl bg-muted">
          <Icon className="size-6 text-muted-foreground" />
        </div>
        <p className="mt-4 max-w-md text-sm text-muted-foreground">{description}</p>
        {phase && (
          <Badge variant="secondary" className="mt-4">
            Coming in {phase}
          </Badge>
        )}
      </div>
    </div>
  );
}
