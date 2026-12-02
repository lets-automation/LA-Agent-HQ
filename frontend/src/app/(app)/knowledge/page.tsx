"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { ConfirmButton } from "@/components/confirm-button";
import { useRef, useState } from "react";
import useSWR from "swr";
import { AlertCircle, CheckCircle2, Download, FileUp, Loader2, RefreshCw, Search, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { MemoryNotes } from "@/components/knowledge/memory-notes";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import { cn } from "@/lib/utils";

type Doc = {
  id: number;
  title: string;
  filename: string;
  size: number;
  status: "processing" | "ready" | "failed";
  error: string | null;
  chunk_count: number;
  embedder: string;
  stale: boolean;
  created_at: string | null;
};

type Hit = { doc_id: number; title: string; chunk: number; text: string; score: number };

const ACCEPT = ".pdf,.docx,.xlsx,.md,.txt,.csv";

function Documents() {
  const me = useMe();
  const isAdmin = me.role === "admin";
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const { data: docs, mutate, error: docsError } = useSWR<Doc[]>("/api/knowledge", {
    refreshInterval: (d) => (d?.some((x) => x.status === "processing") ? 2000 : 0),
  });

  async function upload(list: FileList | File[]) {
    const form = new FormData();
    Array.from(list).forEach((f) => form.append("files", f));
    setUploading(true);
    try {
      await api("/api/knowledge", { method: "POST", body: form });
      toast.success("Uploaded. Indexing runs in the background.");
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Upload failed.");
    } finally {
      setUploading(false);
    }
  }

  async function act(doc: Doc, action: "reindex" | "delete") {
    try {
      await api(action === "delete" ? `/api/knowledge/${doc.id}` : `/api/knowledge/${doc.id}/reindex`, { method: action === "delete" ? "DELETE" : "POST" });
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "That didn't work.");
    }
  }

  return (
    <div className="space-y-4">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          if (e.dataTransfer.files.length) void upload(e.dataTransfer.files);
        }}
        className={cn("flex flex-col items-center rounded-2xl border border-dashed px-6 py-8 text-center", dragging && "border-primary bg-muted/40")}
      >
        <FileUp className="size-6 text-muted-foreground" />
        <p className="mt-2 text-sm">Drop services, pricing, case studies, proposals or SOPs here</p>
        <p className="text-xs text-muted-foreground">PDF, Word, Excel, Markdown, CSV, text · agents search these and cite them</p>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPT}
          hidden
          onChange={(e) => {
            if (e.target.files?.length) void upload(e.target.files);
            e.target.value = "";
          }}
        />
        <Button className="mt-3" size="sm" variant="outline" disabled={uploading} onClick={() => inputRef.current?.click()}>
          {uploading ? <Loader2 className="animate-spin" /> : <FileUp />} Choose files
        </Button>
      </div>

      {!docs && docsError ? (
        <LoadError error={docsError} onRetry={() => void mutate()} />
        ) : !docs ? (
        <Skeleton className="h-32 w-full rounded-2xl" />
      ) : docs.length === 0 ? null : (
        <ul className="divide-y rounded-2xl border" aria-label="Documents">
          {docs.map((d) => (
            <li key={d.id} className="flex items-center gap-3 p-3 text-sm">
              {d.status === "processing" ? (
                <Loader2 className="size-4 shrink-0 animate-spin" aria-label="Indexing" />
              ) : d.status === "failed" ? (
                <AlertCircle className="size-4 shrink-0" style={{ color: "var(--status-critical)" }} aria-label="Failed" />
              ) : (
                <CheckCircle2 className="size-4 shrink-0" style={{ color: "var(--status-good)" }} aria-label="Indexed" />
              )}
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{d.title}</p>
                <p className="truncate text-xs text-muted-foreground">
                  {d.filename} · {(d.size / 1024).toFixed(0)} KB · {ago(d.created_at)} ·{" "}
                  {d.status === "ready"
                    ? `${d.chunk_count} chunks${d.stale ? " · re-index needed (embedding model changed)" : ""}`
                    : d.status === "failed"
                      ? d.error
                      : "indexing…"}
                </p>
              </div>
              <a href={`/api/knowledge/${d.id}/download`} className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground" aria-label={`Download ${d.title}`}>
                <Download className="size-4" />
              </a>
              {isAdmin && (
                <>
                  <Button variant="ghost" size="icon-sm" aria-label={`Re-index ${d.title}`} onClick={() => void act(d, "reindex")}>
                    <RefreshCw />
                  </Button>
                  <ConfirmButton variant="ghost" size="icon-sm" aria-label={`Delete ${d.title}`} title={`Delete “${d.title}” from the knowledge base?`} description="Agents won’t find it in searches any more. This can’t be undone." onConfirm={() => act(d, "delete")}>
                    <Trash2 />
                  </ConfirmButton>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TrySearch() {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const { data: hits, isLoading, error: hitsError, mutate: hitsReload } = useSWR<Hit[]>(query ? `/api/knowledge/search?q=${encodeURIComponent(query)}` : null);
  return (
    <div>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setQuery(q.trim());
        }}
      >
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. WhatsApp chatbot pricing" aria-label="Search the knowledge base" />
        <Button type="submit" disabled={!q.trim()}>
          <Search /> Search
        </Button>
      </form>
      <p className="mt-2 text-xs text-muted-foreground">This is exactly what agents get back from knowledge_search.</p>
      <div className="mt-4 space-y-3">
        {hitsError && <LoadError error={hitsError} what="search results" onRetry={() => void hitsReload()} />}
        {isLoading && <Skeleton className="h-24 w-full rounded-xl" />}
        {hits?.length === 0 && <p className="text-sm text-muted-foreground">No matches. Upload documents that cover this.</p>}
        {hits?.map((h, i) => (
          <div key={`${h.doc_id}-${h.chunk}`} className="rounded-2xl border p-3 text-sm">
            <p className="text-xs text-muted-foreground">
              [{i + 1}] {h.title} · chunk {h.chunk + 1} · relevance {h.score}
            </p>
            <p className="mt-1 line-clamp-6 whitespace-pre-wrap">{h.text}</p>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function KnowledgePage() {
  usePageTitle("Knowledge");
  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-6 md:px-8 md:py-10">
      <h1 className="text-2xl font-semibold tracking-tight">Knowledge</h1>
      <p className="text-sm text-muted-foreground">Your company&rsquo;s documents and memory — what agents know about Lets Automation.</p>
      <Tabs defaultValue="docs" className="mt-6">
        <TabsList>
          <TabsTrigger value="docs">Documents</TabsTrigger>
          <TabsTrigger value="memory">Company memory</TabsTrigger>
          <TabsTrigger value="search">Try a search</TabsTrigger>
        </TabsList>
        <TabsContent value="docs" className="mt-4">
          <Documents />
        </TabsContent>
        <TabsContent value="memory" className="mt-4">
          <p className="mb-3 text-sm text-muted-foreground">Short facts and rules every agent sees in every run — pricing policy, tone, who your ideal clients are.</p>
          <MemoryNotes emptyText="No company notes yet. Add the rules and facts every agent should always follow." />
        </TabsContent>
        <TabsContent value="search" className="mt-4">
          <TrySearch />
        </TabsContent>
      </Tabs>
    </div>
  );
}
