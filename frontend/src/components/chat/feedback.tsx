"use client";

import { useState } from "react";
import { ThumbsDown, ThumbsUp } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { api, ApiError } from "@/lib/api";

/** 👍/👎 on an answer. 👎 asks what was wrong and becomes a lesson for the agent; 👍 offers "save as quality check". */
export function Feedback({ messageId, initial }: { messageId: number; initial: 1 | -1 | null | undefined }) {
  const [rating, setRating] = useState<1 | -1 | null>(initial ?? null);
  const [asking, setAsking] = useState(false);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);

  async function send(value: 1 | -1, note = "") {
    setBusy(true);
    try {
      if (rating === value && !note) {
        await api(`/api/messages/${messageId}/feedback`, { method: "DELETE" });
        setRating(null);
        return;
      }
      const r = await api<{ learning: boolean }>(`/api/messages/${messageId}/feedback`, { method: "PUT", body: JSON.stringify({ rating: value, comment: note }) });
      setRating(value);
      if (value === 1) {
        toast.success("Thanks!", {
          action: {
            label: "Save as quality check",
            onClick: () =>
              void api(`/api/messages/${messageId}/save-check`, { method: "POST" })
                .then(() => toast.success("Saved: it's on the agent's Quality tab"))
                .catch((err) => toast.error(err instanceof ApiError ? err.message : "Couldn't save the check.")),
          },
        });
      } else if (r.learning) {
        toast.success("Thanks. The agent will learn from this.");
      }
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't save your feedback.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Tooltip>
        <TooltipTrigger
          render={<Button variant="ghost" size="icon-sm" aria-label="Good answer" aria-pressed={rating === 1} disabled={busy} onClick={() => void send(1)} />}
        >
          <ThumbsUp className={rating === 1 ? "fill-current" : undefined} />
        </TooltipTrigger>
        <TooltipContent>Good answer</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="Bad answer"
              aria-pressed={rating === -1}
              disabled={busy}
              onClick={() => (rating === -1 ? void send(-1) : setAsking(true))}
            />
          }
        >
          <ThumbsDown className={rating === -1 ? "fill-current" : undefined} />
        </TooltipTrigger>
        <TooltipContent>Bad answer</TooltipContent>
      </Tooltip>

      <Dialog open={asking} onOpenChange={(o) => !o && setAsking(false)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>What was wrong?</DialogTitle>
            <DialogDescription>Optional, but it helps: the agent turns this into a lesson it follows next time.</DialogDescription>
          </DialogHeader>
          <Textarea
            rows={3}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="e.g. Wrong price: always check our pricing document first."
            aria-label="What was wrong"
          />
          <DialogFooter>
            <Button variant="outline" onClick={() => setAsking(false)}>
              Cancel
            </Button>
            <Button
              disabled={busy}
              onClick={() => {
                setAsking(false);
                void send(-1, comment.trim());
                setComment("");
              }}
            >
              Send
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
