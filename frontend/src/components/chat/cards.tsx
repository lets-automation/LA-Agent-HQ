"use client";

import { HireCard } from "@/components/agents/hire-review";
import type { Card } from "@/lib/types";

/** Inline cards an agent produces in chat. Each kind registers its renderer here. */
export function ChatCards({ cards }: { cards: Card[] }) {
  if (cards.length === 0) return null;
  return (
    <div className="mt-3 flex flex-col gap-2">
      {cards.map((card, i) => (
        <ChatCard key={`${card.kind}-${i}`} card={card} />
      ))}
    </div>
  );
}

function ChatCard({ card }: { card: Card }) {
  switch (card.kind) {
    case "hire":
      return <HireCard hireId={Number(card.hire_id)} />;
    default:
      return (
        <div className="rounded-xl border bg-card p-3 text-sm">
          <p className="font-medium">{String(card.title ?? card.kind)}</p>
        </div>
      );
  }
}
