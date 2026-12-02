import Link from "next/link";
import { Download, FileText, Link2, Presentation, Table2 } from "lucide-react";
import { ago, downloadFormat } from "@/lib/format";
import type { Deliverable } from "@/lib/types";

const ICON = { markdown: FileText, file: FileText, link: Link2, dataset: Table2, slides: Presentation };

export function DeliverableList({ items }: { items: Deliverable[] }) {
  if (items.length === 0) return <p className="text-sm text-muted-foreground">No deliverables yet.</p>;
  return (
    <ul className="divide-y rounded-xl border">
      {items.map((d) => {
        const Icon = ICON[d.kind];
        return (
          <li key={d.id} className="flex items-center gap-3 p-3 text-sm">
            <Icon className="size-4 shrink-0 text-muted-foreground" />
            <Link href={`/deliverables/${d.id}`} className="min-w-0 flex-1 truncate font-medium hover:underline">
              {d.title}
            </Link>
            <span className="hidden text-xs text-muted-foreground sm:inline">
              {d.agent_avatar} {d.agent_name} · {ago(d.created_at)}
            </span>
            <a
              href={`/api/deliverables/${d.id}/download?format=${downloadFormat(d.kind).format}`}
              className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
              aria-label={`Download ${d.title}`}
            >
              <Download className="size-4" />
            </a>
          </li>
        );
      })}
    </ul>
  );
}
