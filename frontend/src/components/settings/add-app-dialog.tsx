"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useSWRConfig } from "swr";
import { KeyRound, Link2, Loader2, Terminal } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { api, ApiError } from "@/lib/api";
import type { McpServerRow } from "@/lib/types";
import { AppTile, suggestFromUrl } from "./app-tile";

// Google's official MCP servers (each signs in with Google on the app's page).
const POPULAR = [
  { label: "Gmail", slug: "gmail", url: "https://gmailmcp.googleapis.com/mcp/v1" },
  { label: "Google Calendar", slug: "calendar", url: "https://calendarmcp.googleapis.com/mcp/v1" },
  { label: "Google Drive", slug: "drive", url: "https://drivemcp.googleapis.com/mcp/v1" },
  { label: "Google Docs", slug: "docs", url: "https://docsmcp.googleapis.com/mcp/v1" },
  { label: "Google Sheets", slug: "sheets", url: "https://sheetsmcp.googleapis.com/mcp/v1" },
];

type Draft = { url: string; label: string; slug: string; token: boolean; tokenVar: string; local: boolean; command: string; args: string };
const EMPTY: Draft = { url: "", label: "", slug: "", token: false, tokenVar: "", local: false, command: "npx", args: "" };

/** Add a connected app: paste its address; name and short name fill themselves in. Opens the app's page after. */
export function AddAppDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const router = useRouter();
  const { mutate } = useSWRConfig();
  const [d, setD] = useState<Draft>(EMPTY);
  const [touched, setTouched] = useState(false); // the person edited the name: stop auto-filling it
  const [busy, setBusy] = useState(false);

  function setUrl(url: string) {
    const s = suggestFromUrl(url);
    setD((cur) => ({ ...cur, url, ...(touched ? {} : { label: s.label, slug: s.slug, tokenVar: s.slug ? `${s.slug.toUpperCase()}_TOKEN` : cur.tokenVar }) }));
  }

  async function connect() {
    setBusy(true);
    try {
      const row = await api<McpServerRow>("/api/mcp", {
        method: "POST",
        body: JSON.stringify({
          slug: d.slug.trim().toLowerCase(),
          label: d.label.trim(),
          transport: d.local ? "stdio" : "http",
          url: d.local ? null : d.url.trim(),
          command: d.local ? d.command.trim() : null,
          args: d.local ? d.args.split(/\s+/).filter(Boolean) : [],
          headers: !d.local && d.token ? { Authorization: `Bearer \${${d.tokenVar.trim()}}` } : {},
        }),
      });
      await mutate("/api/mcp");
      toast[row.last_error ? "warning" : "success"](row.last_error ? `${row.label} added, but it didn't connect yet.` : `${row.label} connected: ${row.tools.length} tools.`);
      onOpenChange(false);
      setD(EMPTY);
      setTouched(false);
      router.push(`/settings/apps/${row.id}`);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't add the app.");
    } finally {
      setBusy(false);
    }
  }

  const ready = d.label.trim().length >= 2 && d.slug.trim().length >= 2 && (d.local ? d.command.trim() : d.url.startsWith("http")) && (!d.token || d.tokenVar.trim());
  return (
    <Dialog open={open} onOpenChange={(o) => !busy && onOpenChange(o)}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Add an app</DialogTitle>
          <DialogDescription>Give your agents tools from another app (any MCP server: Gmail, Notion, Sheets, your CRM…).</DialogDescription>
        </DialogHeader>
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (ready && !busy) void connect();
          }}
        >
          {!d.local && (
            <div className="grid gap-2">
              <p className="text-xs font-medium text-muted-foreground">Popular: one click, then sign in on its page</p>
              <div className="flex flex-wrap gap-1.5">
                {POPULAR.map((p) => (
                  <button
                    key={p.slug}
                    type="button"
                    aria-pressed={d.url === p.url}
                    onClick={() => (setTouched(true), setD({ ...d, url: p.url, label: p.label, slug: p.slug, token: false }))}
                    className={`inline-flex items-center gap-1.5 rounded-full border py-1 pr-3 pl-1 text-sm transition-colors hover:bg-muted ${d.url === p.url ? "border-foreground/40 bg-muted" : ""}`}
                  >
                    <AppTile name={p.label} size="sm" className="size-6 rounded-full text-[11px]" /> {p.label}
                  </button>
                ))}
              </div>
            </div>
          )}
          {!d.local && (
            <div className="grid gap-1.5">
              <Label htmlFor="app-url">App address</Label>
              <div className="relative">
                <Link2 className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
                <Input id="app-url" className="pl-9" autoFocus value={d.url} placeholder="https://…/mcp" onChange={(e) => setUrl(e.target.value)} />
              </div>
            </div>
          )}
          <div className="flex items-end gap-3">
            <AppTile name={d.label || "?"} />
            <div className="grid flex-1 gap-1.5">
              <Label htmlFor="app-name">Name</Label>
              <Input id="app-name" value={d.label} placeholder="Gmail" onChange={(e) => (setTouched(true), setD({ ...d, label: e.target.value }))} />
            </div>
            <div className="grid w-32 gap-1.5">
              <Label htmlFor="app-slug">Short name</Label>
              <Input id="app-slug" className="font-mono" value={d.slug} placeholder="gmail" onChange={(e) => (setTouched(true), setD({ ...d, slug: e.target.value }))} />
            </div>
          </div>
          {!d.local && (
            <div className="rounded-xl border p-3">
              <label className="flex items-center justify-between gap-3 text-sm">
                <span className="flex items-center gap-2">
                  <KeyRound className="size-4 text-muted-foreground" aria-hidden /> It needs an access token
                </span>
                <Switch checked={d.token} onCheckedChange={(v) => setD({ ...d, token: v })} aria-label="It needs an access token" />
              </label>
              {d.token && (
                <div className="mt-3 grid gap-1.5">
                  <Label htmlFor="app-var">Name of the .env variable that holds it</Label>
                  <Input id="app-var" className="font-mono" value={d.tokenVar} onChange={(e) => setD({ ...d, tokenVar: e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "") })} />
                  <p className="text-xs text-muted-foreground">
                    Put the token in <code className="rounded bg-muted px-1">.env</code> as <code className="rounded bg-muted px-1">{d.tokenVar || "NAME"}=…</code>. The app never stores it.
                  </p>
                </div>
              )}
            </div>
          )}
          <details className="text-sm" open={d.local}>
            <summary className="flex cursor-pointer items-center gap-1.5 text-muted-foreground select-none">
              <Terminal className="size-4" aria-hidden /> Advanced: run the app on this server instead
            </summary>
            <div className="mt-3 grid gap-3">
              <label className="flex items-center justify-between gap-3">
                Start it with a command
                <Switch checked={d.local} onCheckedChange={(v) => setD({ ...d, local: v })} aria-label="Start it with a command" />
              </label>
              {d.local && (
                <div className="grid gap-2 sm:grid-cols-[8rem_1fr]">
                  <Input aria-label="Command" className="font-mono" value={d.command} onChange={(e) => setD({ ...d, command: e.target.value })} />
                  <Input aria-label="Arguments" className="font-mono" value={d.args} placeholder="-y @scope/server" onChange={(e) => setD({ ...d, args: e.target.value })} />
                </div>
              )}
            </div>
          </details>
          <details className="rounded-xl bg-muted/50 p-3 text-sm">
            <summary className="cursor-pointer font-medium select-none">How adding an app works</summary>
            <ol className="mt-2 list-decimal space-y-1 pl-5 text-muted-foreground">
              <li>Find the app&rsquo;s MCP address in its docs (it usually ends in <code className="rounded bg-background px-1">/mcp</code>), or pick a popular one above.</li>
              <li>Connect: LA Agent HQ reads the tools it offers and opens the app&rsquo;s page.</li>
              <li>If it asks you to sign in (Google apps do), press <b>Sign in</b> on that page.</li>
              <li>Choose which agents may use it. Reading runs freely; anything that sends, changes or deletes asks you first.</li>
            </ol>
          </details>
          <p className="text-xs text-muted-foreground">
            Only connect apps from developers you trust: agents send them data and act through them.
          </p>
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={!ready || busy}>
              {busy ? (
                <>
                  <Loader2 className="animate-spin" /> Connecting…
                </>
              ) : (
                "Connect"
              )}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
