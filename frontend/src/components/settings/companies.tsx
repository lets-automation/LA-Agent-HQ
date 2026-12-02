"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import useSWR, { mutate as globalMutate } from "swr";
import { AlertTriangle, Building2, CheckCircle2, Download, Loader2, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { selectClass } from "@/components/agents/agent-form";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError } from "@/lib/api";
import type { CompanyRow } from "@/lib/types";

type Start = "starter" | "blank" | "template";

function errText(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

function suggestEnv(name: string) {
  const base = name.toUpperCase().replace(/[^A-Z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40);
  return base ? `${/^[A-Z]/.test(base) ? base : `C_${base}`}_ANTHROPIC_API_KEY` : "";
}

/** Settings → Companies: separate AI offices (e.g. for clients), each with isolated data and its own API key. */
export function Companies() {
  const router = useRouter();
  const { data, mutate, error: dataError } = useSWR<CompanyRow[]>("/api/companies");
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [mission, setMission] = useState("");
  const [keyEnv, setKeyEnv] = useState("");
  const [keyTouched, setKeyTouched] = useState(false);
  const [start, setStart] = useState<Start>("starter");
  const [template, setTemplate] = useState<{ name: string; data: unknown } | null>(null);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState<CompanyRow | null>(null);
  const [confirm, setConfirm] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  async function readTemplate(file: File) {
    try {
      const parsed = JSON.parse(await file.text());
      setTemplate({ name: file.name, data: parsed });
      if (!name && parsed?.company?.name) setName(`${parsed.company.name} (copy)`);
    } catch {
      toast.error("That file isn't valid JSON.");
    }
  }

  async function create() {
    setSaving(true);
    try {
      const r = await api<{ company: CompanyRow; warnings: string[] }>("/api/companies", {
        method: "POST",
        body: JSON.stringify({ name, mission, key_env: keyEnv, start, template: start === "template" ? template?.data : undefined }),
      });
      toast.success(`${r.company.name} created with ${r.company.agents} agent(s)`);
      r.warnings.slice(0, 3).forEach((w) => toast.warning(w));
      setCreating(false);
      setName("");
      setMission("");
      setKeyEnv("");
      setKeyTouched(false);
      setTemplate(null);
      await mutate();
    } catch (err) {
      toast.error(errText(err, "Couldn't create the company."));
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!deleting) return;
    try {
      await api(`/api/companies/${deleting.id}/delete`, { method: "POST", body: JSON.stringify({ confirm_name: confirm }) });
      toast.success(`${deleting.name} deleted`);
      const wasCurrent = deleting.current;
      setDeleting(null);
      setConfirm("");
      if (wasCurrent) {
        await globalMutate(() => true, undefined, { revalidate: true });
        router.push("/");
      } else await mutate();
    } catch (err) {
      toast.error(errText(err, "Couldn't delete it."));
    }
  }

  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void mutate()} />;

  if (!data) return <Skeleton className="h-32 w-full" />;
  return (
    <div className="space-y-3" id="companies">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          Run separate AI offices, for example one per client. Each has its own agents, chats, tasks, leads, knowledge and budget, and its own
          Anthropic API key. Your subscriptions stay with your own company.
        </p>
        <Button size="sm" onClick={() => setCreating(true)}>
          <Plus /> New company
        </Button>
      </div>
      <ul className="divide-y rounded-xl border">
        {data.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
            <div className="min-w-0">
              <p className="flex items-center gap-2 font-medium">
                <Building2 className="size-4 text-muted-foreground" /> {c.name}
                {c.primary && <Badge>Yours</Badge>}
                {c.current && <Badge variant="outline">Open now</Badge>}
                {c.paused && <Badge variant="secondary">Paused</Badge>}
              </p>
              <p className="mt-0.5 flex items-center gap-1 text-xs text-muted-foreground">
                {c.agents} agent{c.agents === 1 ? "" : "s"} ·{" "}
                {c.primary ? (
                  "uses your API key / subscription"
                ) : c.key_set ? (
                  <>
                    <CheckCircle2 className="size-3" style={{ color: "var(--status-good)" }} /> key {c.key_env} is set
                  </>
                ) : (
                  <>
                    <AlertTriangle className="size-3" style={{ color: "var(--status-warning)" }} /> add {c.key_env} to .env, then restart api + worker
                  </>
                )}
              </p>
            </div>
            <div className="flex items-center gap-1">
              <a href={`/api/companies/${c.id}/export`} className={buttonVariants({ variant: "ghost", size: "sm" })} download>
                <Download className="size-4" /> Template
              </a>
              {!c.primary && (
                <Button variant="ghost" size="icon-sm" aria-label={`Delete ${c.name}`} onClick={() => setDeleting(c)}>
                  <Trash2 />
                </Button>
              )}
            </div>
          </li>
        ))}
      </ul>

      <Dialog open={creating} onOpenChange={(o) => !o && setCreating(false)}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>New company</DialogTitle>
            <DialogDescription>A separate AI office with its own data. It runs on its own Anthropic API key, never on yours or your subscription.</DialogDescription>
          </DialogHeader>
          <div className="grid gap-3">
            <div>
              <Label htmlFor="new-co-name">Name</Label>
              <Input
                id="new-co-name"
                value={name}
                placeholder="Kiran Gems"
                onChange={(e) => {
                  setName(e.target.value);
                  if (!keyTouched) setKeyEnv(suggestEnv(e.target.value));
                }}
              />
            </div>
            <div>
              <Label htmlFor="new-co-mission">Mission (optional)</Label>
              <Textarea id="new-co-mission" rows={2} value={mission} onChange={(e) => setMission(e.target.value)} placeholder="Grow Kiran Gems' export orders with AI automation." />
            </div>
            <div>
              <Label htmlFor="co-key">API key variable in .env</Label>
              <Input
                id="co-key"
                className="font-mono"
                value={keyEnv}
                onChange={(e) => {
                  setKeyTouched(true);
                  setKeyEnv(e.target.value.toUpperCase());
                }}
              />
              <p className="mt-1 text-xs text-muted-foreground">
                Put <code className="rounded bg-muted px-1">{keyEnv || "NAME_ANTHROPIC_API_KEY"}=sk-ant-api…</code> (the client&rsquo;s own key) in .env, then run{" "}
                <code className="rounded bg-muted px-1">docker compose up -d api worker</code>.
              </p>
            </div>
            <div>
              <Label htmlFor="co-start">Start with</Label>
              <select id="co-start" className={`${selectClass} mt-1`} value={start} onChange={(e) => setStart(e.target.value as Start)}>
                <option value="starter">The starter team (Chief + 6 specialists)</option>
                <option value="blank">Just a Chief (it hires the rest)</option>
                <option value="template">A template file (exported from a company)</option>
              </select>
            </div>
            {start === "template" && (
              <div className="flex items-center gap-2">
                <input ref={fileRef} type="file" accept="application/json,.json" className="hidden" onChange={(e) => e.target.files?.[0] && void readTemplate(e.target.files[0])} />
                <Button type="button" variant="outline" size="sm" onClick={() => fileRef.current?.click()}>
                  Choose template…
                </Button>
                <span className="truncate text-sm text-muted-foreground">{template?.name ?? "No file chosen"}</span>
              </div>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button disabled={saving || name.trim().length < 2 || keyEnv.length < 3 || (start === "template" && !template)} onClick={() => void create()}>
              {saving ? <Loader2 className="size-4 animate-spin" /> : null} Create
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={deleting !== null} onOpenChange={(o) => !o && (setDeleting(null), setConfirm(""))}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete {deleting?.name}?</DialogTitle>
            <DialogDescription>
              This permanently deletes the company and all its data: agents, chats, tasks, leads, knowledge, memory and history. It can&rsquo;t be undone.
              Download its template first if you may need the team setup again.
            </DialogDescription>
          </DialogHeader>
          <div>
            <Label htmlFor="co-confirm">Type the company name to confirm</Label>
            <Input id="co-confirm" value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder={deleting?.name} />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => (setDeleting(null), setConfirm(""))}>
              Cancel
            </Button>
            <Button variant="destructive" disabled={confirm.trim() !== deleting?.name} onClick={() => void remove()}>
              Delete forever
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
