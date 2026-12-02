"use client";

import { ConfirmButton } from "@/components/confirm-button";
import { useState } from "react";
import useSWR from "swr";
import { AlertTriangle, Loader2, Plug, Plus, RefreshCw, Trash2, X } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { selectClass } from "@/components/agents/agent-form";
import { EmptyState } from "@/components/empty-state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { McpServerRow, McpPolicy } from "@/lib/types";

type Pair = { key: string; value: string };
type Draft = { slug: string; label: string; transport: "http" | "stdio"; url: string; command: string; args: string; headers: Pair[]; env: Pair[] };
const EMPTY: Draft = { slug: "", label: "", transport: "http", url: "", command: "npx", args: "", headers: [], env: [] };

const POLICY_LABEL: Record<McpPolicy, string> = { allow: "Allowed", ask: "Ask first", off: "Off" };

function errText(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

function Pairs({ label, hint, rows, onChange, keyPlaceholder }: { label: string; hint: string; rows: Pair[]; onChange: (rows: Pair[]) => void; keyPlaceholder: string }) {
  return (
    <div>
      <Label className="text-xs text-muted-foreground">{label}</Label>
      <div className="mt-1 space-y-2">
        {rows.map((r, i) => (
          <div key={i} className="flex gap-2">
            <Input value={r.key} placeholder={keyPlaceholder} aria-label={`${label} name`} onChange={(e) => onChange(rows.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)))} />
            <Input value={r.value} placeholder="${MY_TOKEN}" className="font-mono" aria-label={`${label} value`} onChange={(e) => onChange(rows.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))} />
            <Button type="button" variant="ghost" size="icon" aria-label="Remove" onClick={() => onChange(rows.filter((_, j) => j !== i))}>
              <X className="size-4" />
            </Button>
          </div>
        ))}
        <Button type="button" variant="outline" size="sm" onClick={() => onChange([...rows, { key: "", value: "" }])}>
          <Plus className="size-4" /> Add
        </Button>
      </div>
      <p className="mt-1 text-xs text-muted-foreground">{hint}</p>
    </div>
  );
}

function ServerCard({ s, onChange }: { s: McpServerRow; onChange: () => Promise<unknown> }) {
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<unknown>, ok?: string) {
    setBusy(true);
    try {
      await fn();
      if (ok) toast.success(ok);
    } catch (err) {
      toast.error(errText(err, "Something went wrong."));
    } finally {
      await onChange();
      setBusy(false);
    }
  }

  return (
    <div className="rounded-xl border p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex items-center gap-2 font-medium">
            <Plug className="size-4 text-muted-foreground" /> {s.label}
            <Badge variant="outline" className="font-mono">
              {s.agent_tool}
            </Badge>
            {!s.enabled && <Badge variant="secondary">Off</Badge>}
          </p>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">
            {s.transport === "http" ? s.url : `${s.command} ${s.args.join(" ")}`} · {s.tools.length} tool{s.tools.length === 1 ? "" : "s"}
            {s.refreshed_at ? ` · checked ${ago(s.refreshed_at)}` : ""}
          </p>
        </div>
        <div className="flex items-center gap-1">
          <Switch
            checked={s.enabled}
            aria-label={`${s.label} on/off`}
            onCheckedChange={(on) => void run(() => api(`/api/mcp/${s.id}`, { method: "PATCH", body: JSON.stringify({ enabled: on }) }))}
          />
          <Button variant="ghost" size="icon-sm" aria-label={`Refresh ${s.label}`} disabled={busy} onClick={() => void run(() => api(`/api/mcp/${s.id}/refresh`, { method: "POST" }), "Tools refreshed")}>
            {busy ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          </Button>
          <ConfirmButton variant="ghost" size="icon-sm" aria-label={`Remove ${s.label}`} disabled={busy} title={`Remove the app “${s.label}”?`} description="Agents lose its tools; actions waiting for approval from it can’t run any more." confirmLabel="Remove" onConfirm={() => run(() => api(`/api/mcp/${s.id}`, { method: "DELETE" }), "Removed")}>
            <Trash2 />
          </ConfirmButton>
        </div>
      </div>
      {s.last_error && (
        <p className="mt-2 flex items-start gap-2 text-sm text-destructive">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" /> {s.last_error}
        </p>
      )}
      {s.tools.length > 0 && (
        <ul className="mt-3 divide-y rounded-lg border">
          {s.tools.map((t) => (
            <li key={t.name} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
              <div className="min-w-0 flex-1">
                <p className="font-mono text-sm">
                  {t.name}
                  {t.read_only && <span className="ml-2 font-sans text-xs text-muted-foreground">read-only</span>}
                  {t.destructive && <span className="ml-2 font-sans text-xs" style={{ color: "var(--status-critical)" }}>destructive</span>}
                </p>
                {t.description && <p className="truncate text-xs text-muted-foreground">{t.description}</p>}
              </div>
              <select
                className={`${selectClass} h-8 w-32`}
                value={t.policy}
                aria-label={`Policy for ${t.name}`}
                onChange={(e) => void run(() => api(`/api/mcp/${s.id}/policies`, { method: "PUT", body: JSON.stringify({ policies: { [t.name]: e.target.value } }) }))}
              >
                {(Object.keys(POLICY_LABEL) as McpPolicy[]).map((p) => (
                  <option key={p} value={p}>
                    {POLICY_LABEL[p]}
                  </option>
                ))}
              </select>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Settings → Plugins → Connected apps: MCP servers agents can use, with Allowed / Ask first / Off per action. */
export function ConnectedApps() {
  const { data, mutate, error: dataError } = useSWR<McpServerRow[]>("/api/mcp");
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [saving, setSaving] = useState(false);

  async function save() {
    setSaving(true);
    const toObj = (rows: Pair[]) => Object.fromEntries(rows.filter((r) => r.key.trim()).map((r) => [r.key.trim(), r.value.trim()]));
    try {
      const s = await api<McpServerRow>("/api/mcp", {
        method: "POST",
        body: JSON.stringify({
          slug: draft.slug.trim().toLowerCase(),
          label: draft.label.trim(),
          transport: draft.transport,
          url: draft.transport === "http" ? draft.url.trim() : null,
          command: draft.transport === "stdio" ? draft.command.trim() : null,
          args: draft.transport === "stdio" ? draft.args.split(/\s+/).filter(Boolean) : [],
          headers: draft.transport === "http" ? toObj(draft.headers) : {},
          env: draft.transport === "stdio" ? toObj(draft.env) : {},
        }),
      });
      if (s.last_error) toast.error(`Added, but: ${s.last_error}`);
      else toast.success(`${s.label} connected: ${s.tools.length} tool(s)`);
      setAdding(false);
      setDraft(EMPTY);
      await mutate();
    } catch (err) {
      toast.error(errText(err, "Couldn't add the connection."));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          Give agents tools from other apps over MCP (Google Sheets, Notion, your CRM, Zapier…). Grant a whole app on an agent&rsquo;s Tools tab.
        </p>
        <Button size="sm" onClick={() => setAdding(true)}>
          <Plus /> Add app
        </Button>
      </div>
      {!data && dataError ? (
        <LoadError error={dataError} onRetry={() => void mutate()} />
        ) : !data ? (
        <Skeleton className="h-24 w-full" />
      ) : data.length === 0 ? (
        <EmptyState icon={Plug} title="No connected apps" description="Add an MCP server by URL, or by command (for servers you run with npx)." />
      ) : (
        data.map((s) => <ServerCard key={s.id} s={s} onChange={() => mutate()} />)
      )}

      <Dialog open={adding} onOpenChange={(o) => !o && setAdding(false)}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>Connect an app (MCP)</DialogTitle>
            <DialogDescription>Tokens stay in .env: write ${"{"}NAME{"}"} here and put NAME=… in .env, then restart the api and worker.</DialogDescription>
          </DialogHeader>
          <form
            className="grid gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              void save();
            }}
          >
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <Label htmlFor="mcp-label">Name</Label>
                <Input id="mcp-label" value={draft.label} placeholder="Google Sheets" onChange={(e) => setDraft({ ...draft, label: e.target.value })} />
              </div>
              <div>
                <Label htmlFor="mcp-slug">Short name</Label>
                <Input id="mcp-slug" value={draft.slug} placeholder="sheets" className="font-mono" onChange={(e) => setDraft({ ...draft, slug: e.target.value })} />
              </div>
            </div>
            <div>
              <Label htmlFor="mcp-transport">How to reach it</Label>
              <select id="mcp-transport" className={`${selectClass} mt-1`} value={draft.transport} onChange={(e) => setDraft({ ...draft, transport: e.target.value as Draft["transport"] })}>
                <option value="http">URL (Streamable HTTP)</option>
                <option value="stdio">Command on the server (stdio)</option>
              </select>
            </div>
            {draft.transport === "http" ? (
              <>
                <div>
                  <Label htmlFor="mcp-url">Server URL</Label>
                  <Input id="mcp-url" value={draft.url} placeholder="https://mcp.example.com/mcp" onChange={(e) => setDraft({ ...draft, url: e.target.value })} />
                </div>
                <Pairs label="Headers" keyPlaceholder="Authorization" hint="Value must be a .env reference, e.g. ${SHEETS_TOKEN}." rows={draft.headers} onChange={(headers) => setDraft({ ...draft, headers })} />
              </>
            ) : (
              <>
                <div className="grid gap-3 sm:grid-cols-[8rem_1fr]">
                  <div>
                    <Label htmlFor="mcp-cmd">Command</Label>
                    <Input id="mcp-cmd" value={draft.command} className="font-mono" onChange={(e) => setDraft({ ...draft, command: e.target.value })} />
                  </div>
                  <div>
                    <Label htmlFor="mcp-args">Arguments</Label>
                    <Input id="mcp-args" value={draft.args} className="font-mono" placeholder="-y @some/mcp-server" onChange={(e) => setDraft({ ...draft, args: e.target.value })} />
                  </div>
                </div>
                <Pairs label="Environment variables" keyPlaceholder="API_KEY" hint="Value must be a .env reference, e.g. ${NOTION_TOKEN}." rows={draft.env} onChange={(env) => setDraft({ ...draft, env })} />
              </>
            )}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setAdding(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={saving || draft.label.trim().length < 2 || draft.slug.trim().length < 2}>
                {saving ? <Loader2 className="size-4 animate-spin" /> : null} Connect
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
