"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import useSWR, { useSWRConfig } from "swr";
import { ArrowLeft, Ban, BookOpen, Copy, Hand, PenLine, RefreshCw, Search, ShieldAlert, ShieldCheck, Trash2, TriangleAlert } from "lucide-react";
import { toast } from "sonner";
import { ConfirmButton } from "@/components/confirm-button";
import { LoadError } from "@/components/load-error";
import { AppTile, prettyTool } from "@/components/settings/app-tile";
import { SignInCard } from "@/components/settings/sign-in-card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useAgents } from "@/hooks/use-agents";
import { usePageTitle } from "@/hooks/use-page-title";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { McpPolicy, McpServerDetail } from "@/lib/types";
import { cn } from "@/lib/utils";

type Tool = McpServerDetail["tools"][number];
type Filter = "all" | "reads" | "changes" | "off";

const POLICY: { id: McpPolicy; label: string; icon: typeof ShieldCheck; on: string }[] = [
  { id: "allow", label: "Allow", icon: ShieldCheck, on: "bg-[color:color-mix(in_oklab,var(--status-good)_16%,transparent)] text-[color:var(--status-good)]" },
  { id: "ask", label: "Ask me", icon: Hand, on: "bg-[color:color-mix(in_oklab,var(--status-warning)_18%,transparent)] text-[color:var(--status-warning)]" },
  { id: "off", label: "Off", icon: Ban, on: "bg-muted text-foreground" },
];

/** Connection errors in plain words (the technical text stays at the end for support). */
function plainError(text: string): string {
  const t = text.toLowerCase();
  const plain = t.includes("getaddrinfo") || t.includes("name or service not known") || t.includes("nodename nor servname")
    ? "That address can't be found (check it for typos)."
    : t.includes("401") || t.includes("unauthorized") || t.includes("403")
      ? "The app refused the connection: it needs a sign-in or a valid token."
      : t.includes("timed out") || t.includes("timeout")
        ? "The app didn't answer in time."
        : "";
  return plain ? `${plain} (${text.replace(/\.$/, "")})` : text.replace(/\.?$/, ".");
}

function kind(t: Tool): "reads" | "changes" {
  return t.read_only ? "reads" : "changes";
}

/** One connected app: what it lets agents do, who can use it, and how it's connected. */
export default function AppPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { mutate: mutateKey } = useSWRConfig();
  const { data: app, error, mutate } = useSWR<McpServerDetail>(`/api/mcp/${id}`);
  const { data: allAgents, mutate: refreshAgents } = useAgents();
  usePageTitle(app?.label ?? "Connected app");
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);

  const counts = useMemo(() => {
    const tools = app?.tools ?? [];
    return {
      all: tools.length,
      reads: tools.filter((t) => t.policy !== "off" && kind(t) === "reads").length,
      changes: tools.filter((t) => t.policy !== "off" && kind(t) === "changes").length,
      off: tools.filter((t) => t.policy === "off").length,
    };
  }, [app]);

  if (!app && error) {
    return (
      <div className="mx-auto max-w-5xl p-6 md:p-10">
        <LoadError error={error} what="this app" onRetry={() => void mutate()} />
      </div>
    );
  }
  if (!app) return <Skeleton className="m-6 h-80 max-w-5xl rounded-2xl md:m-10" />;

  async function act(fn: () => Promise<unknown>, ok?: string) {
    setBusy(true);
    try {
      await fn();
      if (ok) toast.success(ok);
      await Promise.all([mutate(), mutateKey("/api/mcp")]);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  function setPolicies(policies: Record<string, McpPolicy>, ok?: string) {
    // Optimistic: the control flips at once; the server confirms.
    void mutate({ ...app!, tools: app!.tools.map((t) => (t.name in policies ? { ...t, policy: policies[t.name] } : t)) }, { revalidate: false });
    void act(() => api(`/api/mcp/${app!.id}/policies`, { method: "PUT", body: JSON.stringify({ policies }) }), ok);
  }

  async function setAccess(agentId: number, on: boolean) {
    const agent = allAgents?.find((a) => a.id === agentId);
    if (!agent) return;
    const tools = on ? [...new Set([...(agent.tools ?? []), app!.agent_tool])] : (agent.tools ?? []).filter((t) => t !== app!.agent_tool);
    await act(() => api(`/api/agents/${agentId}`, { method: "PATCH", body: JSON.stringify({ tools }) }), on ? `${agent.name} can use ${app!.label}` : `${agent.name} can't use ${app!.label} any more`);
    await refreshAgents();
  }

  const q = query.trim().toLowerCase();
  const tools = app.tools.filter(
    (t) =>
      (filter === "all" || (filter === "off" ? t.policy === "off" : t.policy !== "off" && kind(t) === filter)) &&
      (!q || `${t.name} ${t.description}`.toLowerCase().includes(q)),
  );
  const state = !app.enabled ? "Off" : app.last_error ? "Problem" : app.signin === "required" ? "Needs sign-in" : "Connected";
  const stateColor = state === "Connected" ? "var(--status-good)" : state === "Off" ? "var(--muted-foreground)" : "var(--status-warning)";
  const withAccess = app.agents.filter((a) => a.has_access);

  return (
    <div className="mx-auto w-full max-w-5xl space-y-6 px-4 py-6 md:px-8 md:py-10">
      <Link href="/settings#plugins" className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Plugins
      </Link>

      {/* Header */}
      <header className="flex flex-wrap items-start gap-4">
        <AppTile name={app.label} size="lg" />
        <div className="min-w-0 flex-1">
          <h1 className="truncate text-2xl font-semibold tracking-tight">{app.label}</h1>
          <p className="mt-0.5 flex flex-wrap items-center gap-x-2 text-sm text-muted-foreground">
            <span className="inline-flex items-center gap-1.5 font-medium" style={{ color: stateColor }}>
              <span className="size-2 rounded-full" style={{ background: stateColor }} /> {state}
            </span>
            <span>·</span>
            <span className="truncate">{app.host ?? (app.transport === "stdio" ? "Runs on this server" : "Connected app")}</span>
            <span>·</span>
            <span className="font-mono text-xs">{app.agent_tool}</span>
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label className="flex items-center gap-2 rounded-lg border px-3 py-1.5 text-sm">
            {app.enabled ? "On" : "Off"}
            <Switch checked={app.enabled} disabled={busy} aria-label={`${app.label} on/off`} onCheckedChange={(on) => void act(() => api(`/api/mcp/${app.id}`, { method: "PATCH", body: JSON.stringify({ enabled: on }) }))} />
          </label>
          <Button variant="outline" disabled={busy} onClick={() => void act(() => api(`/api/mcp/${app.id}/refresh`, { method: "POST" }), "Checked again")}>
            <RefreshCw className={busy ? "animate-spin" : undefined} /> Refresh
          </Button>
          <ConfirmButton
            variant="ghost"
            size="icon"
            aria-label={`Remove ${app.label}`}
            title={`Remove ${app.label}?`}
            description="Every agent loses its tools, and actions from it that are waiting for approval can't run any more."
            confirmLabel="Remove"
            onConfirm={() => api(`/api/mcp/${app.id}`, { method: "DELETE" }).then(() => mutateKey("/api/mcp")).then(() => router.push("/settings#plugins"))}
          >
            <Trash2 />
          </ConfirmButton>
        </div>
      </header>

      {/* Honest status banners */}
      {app.last_error && (
        <div role="alert" className="flex gap-3 rounded-2xl border border-destructive/30 bg-destructive/5 p-4 text-sm">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" />
          <span>
            <span className="font-medium">It didn&rsquo;t connect.</span> {plainError(app.last_error)} Fix the address or token, then press Refresh.
          </span>
        </div>
      )}
      <SignInCard app={app} onChanged={() => void Promise.all([mutate(), mutateKey("/api/mcp")])} />

      {/* What agents can do */}
      <section aria-label="What agents can do" className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {(
          [
            { id: "all", label: "Tools", value: counts.all, hint: "everything it offers", icon: BookOpen },
            { id: "reads", label: "Run freely", value: counts.reads, hint: "read-only, no approval", icon: ShieldCheck },
            { id: "changes", label: "Change things", value: counts.changes, hint: "write, send or delete", icon: PenLine },
            { id: "off", label: "Turned off", value: counts.off, hint: "agents never see these", icon: Ban },
          ] as const
        ).map((s) => (
          <button
            key={s.id}
            type="button"
            aria-pressed={filter === s.id}
            onClick={() => setFilter(s.id)}
            className={cn("rounded-2xl border p-4 text-left transition-colors hover:bg-muted/40", filter === s.id && "border-foreground/30 bg-muted/50")}
          >
            <s.icon className="size-4 text-muted-foreground" aria-hidden />
            <p className="mt-2 text-2xl font-semibold tabular-nums">{s.value}</p>
            <p className="text-sm font-medium">{s.label}</p>
            <p className="text-xs text-muted-foreground">{s.hint}</p>
          </button>
        ))}
      </section>

      <div className="grid gap-6 lg:grid-cols-[1fr_18rem]">
        {/* Tools */}
        <section aria-label="Tools" className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="mr-auto font-medium">Tools</h2>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setPolicies(Object.fromEntries(app.tools.filter((t) => t.read_only).map((t) => [t.name, "allow"])), "Read-only tools run freely")}>
              Allow all reads
            </Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setPolicies(Object.fromEntries(app.tools.filter((t) => !t.read_only).map((t) => [t.name, "ask"])), "Every change asks you first")}>
              Ask for all changes
            </Button>
          </div>
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input className="pl-9" value={query} placeholder={`Search ${app.tools.length} tools`} aria-label="Search tools" onChange={(e) => setQuery(e.target.value)} />
          </div>
          {app.tools.length === 0 ? (
            <p className="rounded-2xl border border-dashed p-8 text-center text-sm text-muted-foreground">No tools yet. Press Refresh once it connects.</p>
          ) : tools.length === 0 ? (
            <p className="p-6 text-center text-sm text-muted-foreground">No tools match.</p>
          ) : (
            <ul className="divide-y rounded-2xl border" aria-label={`${app.label} tools`}>
              {tools.map((t) => (
                <li key={t.name} className={cn("flex flex-wrap items-center gap-3 p-3", t.policy === "off" && "opacity-60")}>
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{prettyTool(t.name)}</span>
                      {t.read_only ? (
                        <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">reads</span>
                      ) : t.destructive ? (
                        <span className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px]" style={{ color: "var(--status-critical)", background: "color-mix(in oklab, var(--status-critical) 10%, transparent)" }}>
                          <ShieldAlert className="size-3" /> can delete
                        </span>
                      ) : (
                        <span className="rounded px-1.5 py-0.5 text-[11px]" style={{ color: "var(--status-warning)", background: "color-mix(in oklab, var(--status-warning) 12%, transparent)" }}>
                          changes things
                        </span>
                      )}
                      <code className="text-[11px] text-muted-foreground">{t.name}</code>
                    </span>
                    {t.description && <span className="mt-0.5 line-clamp-2 block text-sm text-muted-foreground">{t.description}</span>}
                  </span>
                  <span className="flex shrink-0 rounded-lg border p-0.5" role="radiogroup" aria-label={`Permission for ${prettyTool(t.name)}`}>
                    {POLICY.map((p) => (
                      <button
                        key={p.id}
                        type="button"
                        role="radio"
                        aria-checked={t.policy === p.id}
                        disabled={busy && t.policy !== p.id}
                        onClick={() => t.policy !== p.id && setPolicies({ [t.name]: p.id })}
                        className={cn("inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs transition-colors", t.policy === p.id ? cn("font-medium", p.on) : "text-muted-foreground hover:text-foreground")}
                      >
                        <p.icon className="size-3.5" aria-hidden /> {p.label}
                      </button>
                    ))}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Side */}
        <aside className="space-y-4">
          <section className="rounded-2xl border p-4">
            <h2 className="text-sm font-medium">Who can use it</h2>
            <p className="text-xs text-muted-foreground">
              {withAccess.length ? `${withAccess.length} of ${app.agents.length} agents` : "No agent yet: switch one on."}
            </p>
            <ul className="mt-3 space-y-2">
              {app.agents.map((a) => (
                <li key={a.id} className="flex items-center gap-2 text-sm">
                  <span aria-hidden>{a.avatar}</span>
                  <span className="min-w-0 flex-1 truncate">{a.name}</span>
                  <Switch checked={a.has_access} disabled={busy} aria-label={`${a.name} can use ${app.label}`} onCheckedChange={(on) => void setAccess(a.id, on)} />
                </li>
              ))}
            </ul>
          </section>

          <section className="space-y-2 rounded-2xl border p-4 text-sm">
            <h2 className="font-medium">Safety</h2>
            {app.host && (
              <p className="text-muted-foreground">
                Agents&rsquo; requests go to <span className="font-medium text-foreground">{app.host}</span>.
              </p>
            )}
            <p className="text-muted-foreground">&ldquo;Allow&rdquo; runs at once. &ldquo;Ask me&rdquo; waits in Approvals (and on Telegram). &ldquo;Off&rdquo; hides the tool from agents.</p>
            <p className="text-muted-foreground">
              Sign-in:{" "}
              <span className="font-medium text-foreground">
                {app.signin === "required"
                  ? "needed"
                  : app.signin === "signed_in"
                    ? `signed in${app.oauth?.account ? ` as ${app.oauth.account}` : ""}`
                    : app.signin === "token"
                      ? "token from .env"
                      : "not needed"}
              </span>
            </p>
          </section>

          <section className="space-y-2 rounded-2xl border p-4 text-sm">
            <h2 className="font-medium">Connection</h2>
            {app.url && (
              <div className="flex items-center gap-1">
                <code className="min-w-0 flex-1 truncate rounded bg-muted px-1.5 py-0.5 text-xs" title={app.url}>
                  {app.url}
                </code>
                <Button size="icon-sm" variant="ghost" aria-label="Copy address" onClick={() => void navigator.clipboard.writeText(app.url ?? "").then(() => toast.success("Copied"))}>
                  <Copy />
                </Button>
              </div>
            )}
            {app.transport === "stdio" && <code className="block truncate rounded bg-muted px-1.5 py-0.5 text-xs">{[app.command, ...app.args].join(" ")}</code>}
            <p className="text-muted-foreground">Last checked {ago(app.refreshed_at)}.</p>
            {Object.keys(app.headers).length > 0 && <p className="text-xs text-muted-foreground">Sends: {Object.keys(app.headers).join(", ")} (from .env)</p>}
          </section>
        </aside>
      </div>
    </div>
  );
}
