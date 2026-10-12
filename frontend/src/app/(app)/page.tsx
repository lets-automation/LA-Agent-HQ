"use client";

import { ArrowUp, Paperclip } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { useMe } from "@/hooks/use-me";

const SUGGESTIONS = [
  "Plan this week's goals for winning more textile clients",
  "We need someone to track competitor AI agencies in Gujarat",
  "Research the top 10 diamond companies in Surat",
  "Draft a LinkedIn post about our WhatsApp automation work",
];

export default function ChatHome() {
  const me = useMe();
  const first = me.name.split(" ")[0];
  const notYet = () => toast.info("Chat with the Chief arrives in Phase 1.");

  return (
    <div className="flex h-full flex-col items-center justify-center px-4 pb-10">
      <div className="w-full max-w-2xl">
        <h1 className="text-center text-2xl font-semibold tracking-tight md:text-3xl">Good to see you, {first}.</h1>
        <p className="mt-2 text-center text-sm text-muted-foreground">What should the company work on? Your Chief agent will plan, hire and delegate.</p>

        <form
          className="mt-8 rounded-3xl border bg-card p-2 shadow-sm focus-within:ring-2 focus-within:ring-ring/40"
          onSubmit={(e) => {
            e.preventDefault();
            notYet();
          }}
        >
          <textarea
            rows={2}
            placeholder="Message the Chief…"
            className="block max-h-48 w-full resize-none bg-transparent px-3 py-2 text-base outline-none placeholder:text-muted-foreground md:text-sm"
          />
          <div className="flex items-center justify-between px-1">
            <Button type="button" variant="ghost" size="icon" aria-label="Attach file" onClick={notYet}>
              <Paperclip />
            </Button>
            <Button type="submit" size="icon" className="rounded-full" aria-label="Send">
              <ArrowUp />
            </Button>
          </div>
        </form>

        <div className="mt-4 grid gap-2 sm:grid-cols-2">
          {SUGGESTIONS.map((s) => (
            <button
              key={s}
              type="button"
              onClick={notYet}
              className="rounded-2xl border px-4 py-3 text-left text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              {s}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
