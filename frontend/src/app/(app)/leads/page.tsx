"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { ConfirmButton } from "@/components/confirm-button";
import { useMemo, useRef, useState } from "react";
import useSWR from "swr";
import { Download, ExternalLink, MessagesSquare, Pencil, Plus, Trash2, Upload } from "lucide-react";
import { toast } from "sonner";
import { selectClass } from "@/components/agents/agent-form";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { LeadConversation } from "@/components/leads/lead-conversation";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { LeadList, LeadRow, LeadStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

const STAGES: { key: LeadStatus; label: string }[] = [
  { key: "new", label: "New" },
  { key: "drafted", label: "Draft waiting" },
  { key: "contacted", label: "Contacted" },
  { key: "replied", label: "Replied" },
  { key: "meeting", label: "Meeting" },
  { key: "proposal_sent", label: "Proposal sent" },
  { key: "won", label: "Won" },
  { key: "lost", label: "Lost" },
];

type Draft = Partial<Record<keyof LeadRow, string>>;

const FIELDS: { key: keyof LeadRow; label: string; placeholder?: string; wide?: boolean }[] = [
  { key: "company", label: "Company" },
  { key: "industry", label: "Industry", placeholder: "Textile, Diamond, Packaging…" },
  { key: "city", label: "City" },
  { key: "website", label: "Website" },
  { key: "phone", label: "Business phone" },
  { key: "email", label: "Business email" },
  { key: "fit_score", label: "Fit score (1-10)" },
  { key: "fit_reason", label: "Why this score", wide: true },
];

function ScoreBadge({ score }: { score: number | null }) {
  if (!score) return <span className="text-muted-foreground">—</span>;
  return (
    <span className="inline-flex min-w-7 items-center justify-center rounded-md border px-1.5 py-0.5 text-xs font-medium tabular-nums" title="Fit score (1-10)">
      {score}
    </span>
  );
}

export default function LeadsPage() {
  usePageTitle("Leads");
  const me = useMe();
  const [status, setStatus] = useState<LeadStatus | "">("");
  const [q, setQ] = useState("");
  const [industry, setIndustry] = useState("");
  const [city, setCity] = useState("");
  const [minScore, setMinScore] = useState("");
  const [editing, setEditing] = useState<LeadRow | "new" | null>(null);
  const [convo, setConvo] = useState<number | null>(null);
  const [draft, setDraft] = useState<Draft>({});
  const fileRef = useRef<HTMLInputElement>(null);

  const params = useMemo(() => {
    const p = new URLSearchParams();
    if (status) p.set("status", status);
    if (q.trim()) p.set("q", q.trim());
    if (industry) p.set("industry", industry);
    if (city) p.set("city", city);
    if (minScore) p.set("min_score", minScore);
    return p.toString();
  }, [status, q, industry, city, minScore]);
  const { data, error, mutate } = useSWR<LeadList>(`/api/leads${params ? `?${params}` : ""}`, { keepPreviousData: true, refreshInterval: 30_000 });

  async function setLeadStatus(lead: LeadRow, next: LeadStatus) {
    try {
      await api(`/api/leads/${lead.id}`, { method: "PATCH", body: JSON.stringify({ status: next }) });
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't update the lead.");
    }
  }

  function open(lead: LeadRow | "new") {
    setDraft(
      lead === "new"
        ? {}
        : Object.fromEntries(FIELDS.map((f) => [f.key, lead[f.key] == null ? "" : String(lead[f.key])]).concat([["notes", lead.notes ?? ""]])),
    );
    setEditing(lead);
  }

  async function save() {
    const body: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(draft)) body[k] = k === "fit_score" ? (v ? Number(v) : null) : v?.trim() || null;
    try {
      if (editing === "new") await api("/api/leads", { method: "POST", body: JSON.stringify(body) });
      else if (editing) await api(`/api/leads/${editing.id}`, { method: "PATCH", body: JSON.stringify(body) });
      setEditing(null);
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't save the lead.");
    }
  }

  async function remove(lead: LeadRow) {
    try {
      await api(`/api/leads/${lead.id}`, { method: "DELETE" });
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't delete the lead.");
    }
  }

  async function importCsv(file: File) {
    const form = new FormData();
    form.append("file", file);
    try {
      const r = await api<{ rows: number; created: number; updated: number; skipped: string[]; unknown_columns: string[] }>("/api/leads/import", {
        method: "POST",
        body: form,
      });
      toast.success(
        `Imported ${r.rows} rows: ${r.created} new, ${r.updated} updated, ${r.skipped.length} skipped` +
          (r.unknown_columns.length ? ` (ignored columns: ${r.unknown_columns.join(", ")})` : ""),
      );
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Import failed.");
    }
  }

  const total = data ? Object.values(data.counts).reduce((a, b) => a + b, 0) : 0;

  return (
    <div className="mx-auto w-full max-w-7xl px-4 py-6 md:px-8 md:py-10">
      <div className="flex flex-wrap items-center gap-2">
        <div className="mr-auto">
          <h1 className="text-2xl font-semibold tracking-tight">Leads</h1>
          <p className="text-sm text-muted-foreground">Public business contacts only. Outreach always waits for your approval.</p>
        </div>
        <input
          ref={fileRef}
          type="file"
          accept=".csv,text/csv"
          hidden
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) void importCsv(f);
            e.target.value = "";
          }}
        />
        <Button variant="outline" onClick={() => fileRef.current?.click()}>
          <Upload /> Import CSV
        </Button>
        <a href={`/api/leads/export.csv${params ? `?${params}` : ""}`} className={buttonVariants({ variant: "outline" })}>
          <Download /> Export
        </a>
        <Button onClick={() => open("new")}>
          <Plus /> Add lead
        </Button>
      </div>

      <div className="mt-6 flex flex-wrap gap-2" role="tablist" aria-label="Pipeline">
        <button
          type="button"
          role="tab"
          aria-selected={status === ""}
          onClick={() => setStatus("")}
          className={cn("rounded-full border px-3 py-1 text-sm", status === "" ? "bg-foreground text-background" : "hover:bg-muted")}
        >
          All <span className="tabular-nums opacity-70">{total}</span>
        </button>
        {STAGES.map((s) => (
          <button
            key={s.key}
            type="button"
            role="tab"
            aria-selected={status === s.key}
            onClick={() => setStatus(s.key)}
            className={cn("rounded-full border px-3 py-1 text-sm", status === s.key ? "bg-foreground text-background" : "hover:bg-muted")}
          >
            {s.label} <span className="tabular-nums opacity-70">{data?.counts[s.key] ?? 0}</span>
          </button>
        ))}
      </div>

      <div className="mt-4 flex flex-wrap gap-2">
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search company, notes, website…" className="h-8 w-64" aria-label="Search leads" />
        <select className={cn(selectClass, "h-8 w-44")} value={industry} onChange={(e) => setIndustry(e.target.value)} aria-label="Industry">
          <option value="">All industries</option>
          {data?.industries.map((i) => (
            <option key={i}>{i}</option>
          ))}
        </select>
        <select className={cn(selectClass, "h-8 w-40")} value={city} onChange={(e) => setCity(e.target.value)} aria-label="City">
          <option value="">All cities</option>
          {data?.cities.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <select className={cn(selectClass, "h-8 w-36")} value={minScore} onChange={(e) => setMinScore(e.target.value)} aria-label="Minimum fit score">
          <option value="">Any fit</option>
          {[9, 8, 7, 6, 5].map((n) => (
            <option key={n} value={n}>
              Fit ≥ {n}
            </option>
          ))}
        </select>
      </div>

      {error && <p className="mt-4 text-sm text-destructive">{error instanceof ApiError ? error.message : "Couldn't load leads."}</p>}

      <div className="mt-4 overflow-x-auto rounded-2xl border">
        {!data ? (
          <Skeleton className="h-64 w-full" />
        ) : data.leads.length === 0 ? (
          <p className="px-6 py-16 text-center text-sm text-muted-foreground">
            No leads yet. The Lead Hunter adds 15–25 every morning, or import a CSV.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Company</TableHead>
                <TableHead>Industry · City</TableHead>
                <TableHead>Contact</TableHead>
                <TableHead>Fit</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Added</TableHead>
                <TableHead className="w-20" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.leads.map((lead) => (
                <TableRow key={lead.id}>
                  <TableCell className="max-w-64">
                    <button type="button" className="block max-w-full truncate text-left font-medium hover:underline" onClick={() => setConvo(lead.id)}>
                      {lead.company}
                    </button>
                    {lead.next_followup_at && <span className="block text-xs text-muted-foreground">Follow-up {lead.followup_step} scheduled</span>}
                    {lead.website && (
                      <a
                        href={lead.website.startsWith("http") ? lead.website : `https://${lead.website}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:underline"
                      >
                        {lead.website.replace(/^https?:\/\//, "").replace(/\/$/, "")} <ExternalLink className="size-3" />
                      </a>
                    )}
                  </TableCell>
                  <TableCell className="text-sm">
                    {lead.industry ?? "—"}
                    <span className="block text-xs text-muted-foreground">{lead.city ?? ""}</span>
                  </TableCell>
                  <TableCell className="text-xs">
                    {lead.phone && <span className="block tabular-nums">{lead.phone}</span>}
                    {lead.email && <span className="block">{lead.email}</span>}
                    {!lead.phone && !lead.email && <span className="text-muted-foreground">—</span>}
                  </TableCell>
                  <TableCell title={lead.fit_reason ?? undefined}>
                    <ScoreBadge score={lead.fit_score} />
                  </TableCell>
                  <TableCell>
                    <select
                      className={cn(selectClass, "h-8 w-36")}
                      value={lead.status}
                      onChange={(e) => void setLeadStatus(lead, e.target.value as LeadStatus)}
                      aria-label={`Status of ${lead.company}`}
                    >
                      {STAGES.map((s) => (
                        <option key={s.key} value={s.key}>
                          {s.label}
                        </option>
                      ))}
                    </select>
                  </TableCell>
                  <TableCell className="text-xs whitespace-nowrap text-muted-foreground">
                    {ago(lead.created_at)}
                    <span className="block">{lead.created_by.startsWith("agent") ? "by agent" : "by staff"}</span>
                  </TableCell>
                  <TableCell className="text-right whitespace-nowrap">
                    <Button variant="ghost" size="icon-sm" aria-label={`Conversation with ${lead.company}`} onClick={() => setConvo(lead.id)}>
                      <MessagesSquare />
                    </Button>
                    <Button variant="ghost" size="icon-sm" aria-label={`Edit ${lead.company}`} onClick={() => open(lead)}>
                      <Pencil />
                    </Button>
                    {me.role === "admin" && (
                      <ConfirmButton variant="ghost" size="icon-sm" aria-label={`Delete ${lead.company}`} title={`Delete the lead ${lead.company}?`} description="Its message history goes too. This can’t be undone." onConfirm={() => remove(lead)}>
                        <Trash2 />
                      </ConfirmButton>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>

      <LeadConversation leadId={convo} onClose={() => setConvo(null)} onChanged={() => void mutate()} />

      <Dialog open={editing !== null} onOpenChange={(o) => !o && setEditing(null)}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>{editing === "new" || editing === null ? "Add a lead" : `Edit ${editing.company}`}</DialogTitle>
            <DialogDescription>Business details only — no personal data about individuals.</DialogDescription>
          </DialogHeader>
          <form
            className="grid gap-3 sm:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault();
              void save();
            }}
          >
            {FIELDS.map((f) => (
              <div key={f.key} className={cn("space-y-1.5", f.wide && "sm:col-span-2")}>
                <Label htmlFor={`lead-${f.key}`}>{f.label}</Label>
                <Input
                  id={`lead-${f.key}`}
                  required={f.key === "company"}
                  type={f.key === "fit_score" ? "number" : "text"}
                  min={f.key === "fit_score" ? 1 : undefined}
                  max={f.key === "fit_score" ? 10 : undefined}
                  placeholder={f.placeholder}
                  value={draft[f.key] ?? ""}
                  onChange={(e) => setDraft((d) => ({ ...d, [f.key]: e.target.value }))}
                />
              </div>
            ))}
            <div className="space-y-1.5 sm:col-span-2">
              <Label htmlFor="lead-notes">Notes</Label>
              <Textarea id="lead-notes" rows={3} value={draft.notes ?? ""} onChange={(e) => setDraft((d) => ({ ...d, notes: e.target.value }))} />
            </div>
            <DialogFooter className="sm:col-span-2">
              <Button type="button" variant="outline" onClick={() => setEditing(null)}>
                Cancel
              </Button>
              <Button type="submit" disabled={!draft.company?.trim()}>
                Save
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
