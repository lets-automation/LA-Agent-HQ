"use client";

import { useState } from "react";
import { AlertCircle, Check, Copy, FileText, ImageIcon, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Feedback } from "./feedback";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { ChatMessage } from "@/lib/types";
import { ChatCards } from "./cards";
import { Markdown } from "./markdown";
import { Steps } from "./steps";

function Attachments({ m }: { m: ChatMessage }) {
  if (m.attachments.length === 0) return null;
  return (
    <div className="mb-2 flex flex-wrap justify-end gap-2">
      {m.attachments.map((a) => (
        <a
          key={a.id}
          href={`/api/files/${a.id}`}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex max-w-60 items-center gap-1.5 rounded-lg border bg-card px-2.5 py-1.5 text-xs hover:bg-muted"
        >
          {a.mime.startsWith("image/") ? <ImageIcon className="size-3.5" /> : <FileText className="size-3.5" />}
          <span className="truncate">{a.filename}</span>
        </a>
      ))}
    </div>
  );
}

export function MessageBubble({
  m,
  avatar,
  live,
  onRegenerate,
}: {
  m: ChatMessage;
  avatar: string;
  live: boolean;
  onRegenerate?: () => void;
}) {
  const [copied, setCopied] = useState(false);

  if (m.role === "user") {
    return (
      <div className="flex flex-col items-end">
        <Attachments m={m} />
        {m.content && <div className="max-w-[85%] rounded-3xl bg-muted px-4 py-2.5 text-[15px] leading-7 whitespace-pre-wrap">{m.content}</div>}
      </div>
    );
  }

  const thinking = live && !m.content && m.steps.length === 0;
  return (
    <div className="group flex gap-3">
      <div className="flex size-8 shrink-0 items-center justify-center rounded-full border bg-card text-base" aria-hidden>
        {avatar}
      </div>
      <div className="min-w-0 flex-1 pt-0.5">
        <Steps steps={m.steps} live={live} />
        {thinking && (
          <div className="flex h-7 items-center gap-1" aria-label="Thinking">
            {[0, 150, 300].map((d) => (
              <span key={d} className="size-1.5 animate-bounce rounded-full bg-muted-foreground/60" style={{ animationDelay: `${d}ms` }} />
            ))}
          </div>
        )}
        {m.content && <Markdown>{m.content}</Markdown>}
        {live && m.content && <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-foreground/60 align-middle" />}
        {m.status === "error" && m.error && (
          <div className="mt-2 flex items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
            <AlertCircle className="mt-0.5 size-4 shrink-0" />
            <span>{m.error}</span>
          </div>
        )}
        <ChatCards cards={m.cards} />
        {!live && (
          <div className="mt-1 flex items-center gap-0.5 opacity-100 transition-opacity md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100">
            {m.content && (
              <Tooltip>
                <TooltipTrigger
                  render={
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label="Copy"
                      onClick={() =>
                        void navigator.clipboard.writeText(m.content).then(() => {
                          setCopied(true);
                          setTimeout(() => setCopied(false), 1500);
                        })
                      }
                    />
                  }
                >
                  {copied ? <Check /> : <Copy />}
                </TooltipTrigger>
                <TooltipContent>Copy</TooltipContent>
              </Tooltip>
            )}
            {m.content && m.status === "complete" && m.id > 0 && <Feedback messageId={m.id} initial={m.feedback} />}
            {onRegenerate && (
              <Tooltip>
                <TooltipTrigger render={<Button variant="ghost" size="icon-sm" aria-label="Regenerate" onClick={onRegenerate} />}>
                  <RotateCcw />
                </TooltipTrigger>
                <TooltipContent>Regenerate</TooltipContent>
              </Tooltip>
            )}
            {m.cost_usd > 0 && <span className="ml-1 text-xs text-muted-foreground tabular-nums">${m.cost_usd.toFixed(m.cost_usd < 0.01 ? 4 : 3)}</span>}
          </div>
        )}
      </div>
    </div>
  );
}
