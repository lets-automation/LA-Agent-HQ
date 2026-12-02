"use client";

import { BarChart3 } from "lucide-react";
import { Markdown } from "@/components/chat/markdown";

type Slide = {
  title: string;
  bullets?: string[];
  table?: { columns: string[]; rows: (string | number)[][] } | null;
  chart?: { type: string; categories: string[]; series: { name: string }[] } | null;
  notes?: string;
};
type Deck = { title: string; subtitle?: string; slides: Slide[] };

function parse(content: string | null | undefined): Deck | null {
  try {
    const d = JSON.parse(content ?? "") as Deck;
    return d && Array.isArray(d.slides) ? d : null;
  } catch {
    return null;
  }
}

/** A readable preview of a PowerPoint deck saved by `make_slides` (the download has the real slides). */
export function SlidesPreview({ content }: { content: string | null | undefined }) {
  const deck = parse(content);
  if (!deck) return <Markdown>{content ?? ""}</Markdown>;
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        PowerPoint deck · {deck.slides.length + 1} slides{deck.subtitle ? ` · ${deck.subtitle}` : ""}. Download it for the designed version.
      </p>
      <ol className="space-y-3" aria-label="Slides">
        {deck.slides.map((s, i) => (
          <li key={i} className="rounded-xl border p-4">
            <p className="text-xs text-muted-foreground">Slide {i + 2}</p>
            <h3 className="mt-0.5 font-medium">{s.title}</h3>
            {s.bullets && s.bullets.length > 0 && (
              <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">
                {s.bullets.map((b, j) => (
                  <li key={j}>{b}</li>
                ))}
              </ul>
            )}
            {s.table && (
              <div className="mt-2 overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr>
                      {s.table.columns.map((c) => (
                        <th key={c} className="border-b px-2 py-1 text-left font-medium">
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {s.table.rows.map((r, j) => (
                      <tr key={j}>
                        {r.map((v, k) => (
                          <td key={k} className="border-b px-2 py-1 tabular-nums">
                            {String(v)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {s.chart && !s.table && (
              <p className="mt-2 flex items-center gap-1.5 text-sm text-muted-foreground">
                <BarChart3 className="size-4" aria-hidden /> {s.chart.type} chart: {s.chart.series.map((x) => x.name).join(", ")} by {s.chart.categories.length} categories
              </p>
            )}
            {s.notes && <p className="mt-2 border-t pt-2 text-xs text-muted-foreground">Speaker notes: {s.notes}</p>}
          </li>
        ))}
      </ol>
    </div>
  );
}
