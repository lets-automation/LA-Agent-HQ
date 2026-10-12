"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowUp, FileText, ImageIcon, Loader2, Paperclip, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { ApiError, uploadFile, type UploadedFile } from "@/lib/api";
import { cn } from "@/lib/utils";

const ACCEPT = ".pdf,.docx,.xlsx,.csv,.txt,.md,.json,.png,.jpg,.jpeg,.gif,.webp";

type Pending = { key: string; name: string; file?: UploadedFile; error?: boolean };

export function Composer({
  onSend,
  busy,
  placeholder,
  autoFocus,
}: {
  onSend: (content: string, files: UploadedFile[]) => void;
  busy: boolean;
  placeholder: string;
  autoFocus?: boolean;
}) {
  const [text, setText] = useState("");
  const [files, setFiles] = useState<Pending[]>([]);
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const areaRef = useRef<HTMLTextAreaElement>(null);
  const uploading = files.some((f) => !f.file && !f.error);
  const ready = files.filter((f) => f.file).map((f) => f.file!);
  const canSend = !busy && !uploading && (text.trim().length > 0 || ready.length > 0);

  useEffect(() => {
    const el = areaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 240)}px`;
  }, [text]);

  async function add(list: FileList | File[]) {
    for (const f of Array.from(list).slice(0, 10)) {
      const key = `${f.name}-${f.size}-${Math.random()}`;
      setFiles((prev) => [...prev, { key, name: f.name }]);
      try {
        const up = await uploadFile(f);
        setFiles((prev) => prev.map((p) => (p.key === key ? { ...p, file: up } : p)));
      } catch (err) {
        toast.error(err instanceof ApiError ? err.message : `Couldn't upload ${f.name}.`);
        setFiles((prev) => prev.filter((p) => p.key !== key));
      }
    }
  }

  function submit() {
    if (!canSend) return;
    onSend(text.trim(), ready);
    setText("");
    setFiles([]);
  }

  return (
    <form
      className={cn(
        "rounded-3xl border bg-card p-2 shadow-sm transition-shadow focus-within:ring-2 focus-within:ring-ring/40",
        dragging && "ring-2 ring-primary/50",
      )}
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        if (e.dataTransfer.files.length) void add(e.dataTransfer.files);
      }}
    >
      {files.length > 0 && (
        <div className="flex flex-wrap gap-2 px-2 pt-1 pb-2">
          {files.map((f) => (
            <span key={f.key} className="inline-flex max-w-56 items-center gap-1.5 rounded-lg border bg-muted/50 px-2 py-1 text-xs">
              {!f.file ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : f.file.mime.startsWith("image/") ? (
                <ImageIcon className="size-3.5" />
              ) : (
                <FileText className="size-3.5" />
              )}
              <span className="truncate">{f.name}</span>
              <button type="button" aria-label={`Remove ${f.name}`} onClick={() => setFiles((p) => p.filter((x) => x.key !== f.key))}>
                <X className="size-3.5 text-muted-foreground hover:text-foreground" />
              </button>
            </span>
          ))}
        </div>
      )}
      <textarea
        ref={areaRef}
        rows={1}
        value={text}
        autoFocus={autoFocus}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            submit();
          }
        }}
        onPaste={(e) => {
          if (e.clipboardData.files.length) {
            e.preventDefault();
            void add(e.clipboardData.files);
          }
        }}
        placeholder={placeholder}
        className="block max-h-60 min-h-11 w-full resize-none bg-transparent px-3 py-2 text-base outline-none placeholder:text-muted-foreground md:text-sm"
      />
      <div className="flex items-center justify-between px-1">
        <input ref={inputRef} type="file" multiple accept={ACCEPT} hidden onChange={(e) => {
            if (e.target.files) void add(e.target.files);
            e.target.value = "";
          }}
        />
        <Button type="button" variant="ghost" size="icon" aria-label="Attach files" onClick={() => inputRef.current?.click()}>
          <Paperclip />
        </Button>
        <Button type="submit" size="icon" className="rounded-full" aria-label="Send" disabled={!canSend}>
          {busy ? <Loader2 className="animate-spin" /> : <ArrowUp />}
        </Button>
      </div>
    </form>
  );
}
