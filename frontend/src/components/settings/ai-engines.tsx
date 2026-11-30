"use client";

import { useEffect, useRef, useState } from "react";
import useSWR from "swr";
import { CheckCircle2, Copy, ExternalLink, KeyRound, Loader2, LogOut, MinusCircle, RefreshCw, Sparkles } from "lucide-react";
import { toast } from "sonner";
import { selectClass } from "@/components/agents/agent-form";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import type { CliEngineStatus, EngineId, EngineLogin, EnginesOverview, EngineTier, GuardSettings } from "@/lib/types";

const TIERS: { tier: EngineTier; label: string; hint: string }[] = [
  { tier: "chief", label: "Chief & managers", hint: "agents set to the chief tier" },
  { tier: "worker", label: "Workers", hint: "agents set to the worker tier" },
  { tier: "cheap", label: "Quick tasks", hint: "titles, lessons, cheap-tier agents" },
];

const META: Record<Exclude<EngineId, "api">, { name: string; plan: string; site: string }> = {
  "claude-cli": { name: "Claude plan", plan: "Claude Pro / Max", site: "claude.ai" },
  "codex-cli": { name: "ChatGPT plan", plan: "ChatGPT Plus / Pro", site: "chatgpt.com" },
};

function errText(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

function untilReset(iso: string | null): string {
  if (!iso) return "";
  const s = (new Date(iso).getTime() - Date.now()) / 1000;
  if (s <= 0) return "resets now";
  if (s < 3600) return `resets in ${Math.ceil(s / 60)} min`;
  if (s < 86400) return `resets in ${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
  return `resets ${new Date(iso).toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" })}`;
}

function UsageBar({ label, used, resetsAt }: { label: string; used: number; resetsAt: string | null }) {
  const pct = Math.max(0, Math.min(100, used));
  const color = pct >= 90 ? "var(--status-critical)" : pct >= 75 ? "var(--status-warning)" : "var(--chart-series)";
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <span>{label}</span>
        <span className="tabular-nums text-muted-foreground">
          {Math.round(pct)}% used{resetsAt ? ` · ${untilReset(resetsAt)}` : ""}
        </span>
      </div>
      <div
        className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-muted"
        role="meter"
        aria-label={`${label} usage`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(pct)}
      >
        <div className="h-full rounded-full transition-[width]" style={{ width: `${pct}%`, background: color }} />
      </div>
    </div>
  );
}

/** Browser sign-in: Claude = open claude.ai, paste the code it shows; ChatGPT = enter the shown code on chatgpt.com. */
function ConnectDialog({ engine, onClose, onConnected }: { engine: Exclude<EngineId, "api">; onClose: () => void; onConnected: () => void }) {
  const [login, setLogin] = useState<EngineLogin | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const finished = useRef(false);
  const meta = META[engine];

  useEffect(() => {
    let alive = true;
    api<EngineLogin>(`/api/engines/${engine}/login`, { method: "POST" })
      .then((l) => alive && setLogin(l))
      .catch((err) => alive && setError(errText(err, "Couldn't start the sign-in.")));
    return () => {
      alive = false; // a newer start replaces this one on the server
    };
  }, [engine]);

  function close() {
    if (!finished.current) void api(`/api/engines/${engine}/login/cancel`, { method: "POST" }).catch(() => undefined);
    onClose();
  }

  // ChatGPT finishes on its own once approved on chatgpt.com: poll.
  useEffect(() => {
    if (engine !== "codex-cli" || login?.state !== "waiting") return;
    const t = setInterval(async () => {
      try {
        const l = await api<EngineLogin>(`/api/engines/${engine}/login`);
        if (l.state === "done") {
          finished.current = true;
          onConnected();
        } else if (l.state === "failed" || l.state === "none") {
          setLogin(l);
          setError(l.error ?? "Sign-in failed. Try again.");
        }
      } catch {
        /* keep polling */
      }
    }, 2000);
    return () => clearInterval(t);
  }, [engine, login?.state, onConnected]);

  async function submitCode() {
    setBusy(true);
    setError(null);
    try {
      const l = await api<EngineLogin>("/api/engines/claude-cli/login/code", { method: "POST", body: JSON.stringify({ code: code.trim() }) });
      if (l.state === "done") {
        finished.current = true;
        onConnected();
      } else {
        setLogin(l);
        setError(l.error ?? "That code didn't work. Use the newest code from claude.ai.");
      }
    } catch (err) {
      setError(errText(err, "Couldn't finish the sign-in."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => !o && close()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Connect your {meta.name}</DialogTitle>
          <DialogDescription>
            Sign in on {meta.site} in a new tab. The login stays with the official {engine === "claude-cli" ? "Claude Code" : "Codex"} app on
            your server; LA Agent HQ never sees your password or keeps tokens.
          </DialogDescription>
        </DialogHeader>

        {!login && !error && (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" /> Preparing a secure sign-in link…
          </p>
        )}

        {login?.url && engine === "claude-cli" && (
          <ol className="space-y-4 text-sm">
            <li>
              <p className="font-medium">1. Sign in on claude.ai</p>
              <a href={login.url} target="_blank" rel="noopener noreferrer" className={buttonVariants({ className: "mt-2" })}>
                Open claude.ai <ExternalLink className="size-4" />
              </a>
            </li>
            <li>
              <Label htmlFor="claude-code" className="font-medium">
                2. Paste the code claude.ai shows
              </Label>
              <form
                className="mt-2 flex gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  void submitCode();
                }}
              >
                <Input
                  id="claude-code"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="Authentication code"
                  autoComplete="off"
                  spellCheck={false}
                />
                <Button type="submit" disabled={busy || code.trim().length < 4}>
                  {busy ? <Loader2 className="size-4 animate-spin" /> : null} Connect
                </Button>
              </form>
            </li>
          </ol>
        )}

        {login?.user_code && engine === "codex-cli" && login.state === "waiting" && (
          <div className="space-y-4 text-sm">
            <div>
              <p className="font-medium">1. Copy this code</p>
              <div className="mt-2 flex items-center gap-2">
                <code className="rounded-lg border bg-muted px-3 py-2 font-mono text-lg tracking-widest">{login.user_code}</code>
                <Button
                  variant="outline"
                  size="icon"
                  aria-label="Copy code"
                  onClick={() => void navigator.clipboard.writeText(login.user_code ?? "").then(() => toast.success("Code copied"))}
                >
                  <Copy className="size-4" />
                </Button>
              </div>
            </div>
            <div>
              <p className="font-medium">2. Enter it on chatgpt.com and approve</p>
              <a href={login.url ?? "#"} target="_blank" rel="noopener noreferrer" className={buttonVariants({ className: "mt-2" })}>
                Open ChatGPT sign-in <ExternalLink className="size-4" />
              </a>
            </div>
            <p className="flex items-center gap-2 text-muted-foreground" role="status">
              <Loader2 className="size-4 animate-spin" /> Waiting for you to approve… this window updates by itself.
            </p>
          </div>
        )}

        {error && (
          <p className="text-sm text-destructive" role="alert">
            {error}
          </p>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={close}>
            Cancel
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function TierModels({ engine, status, agentModels, onSaved }: {
  engine: Exclude<EngineId, "api">;
  status: CliEngineStatus;
  agentModels: Record<EngineTier, string>;
  onSaved: () => void;
}) {
  const [saving, setSaving] = useState(false);
  async function pick(tier: EngineTier, value: string) {
    setSaving(true);
    try {
      await api("/api/engines/models", { method: "PUT", body: JSON.stringify({ engine, ...status.tier_models, [tier]: value }) });
      toast.success("Model saved");
      onSaved();
    } catch (err) {
      toast.error(errText(err, "Couldn't save the model."));
    } finally {
      setSaving(false);
    }
  }
  return (
    <div className="grid gap-3 sm:grid-cols-3">
      {TIERS.map(({ tier, label, hint }) => (
        <div key={tier}>
          <Label htmlFor={`${engine}-${tier}`} className="text-xs text-muted-foreground">
            {label}
          </Label>
          <select
            id={`${engine}-${tier}`}
            className={`${selectClass} mt-1`}
            value={status.tier_models[tier] ?? ""}
            disabled={saving}
            title={hint}
            onChange={(e) => void pick(tier, e.target.value)}
          >
            <option value="">{engine === "claude-cli" ? `Agent's own (${agentModels[tier]})` : "Codex default"}</option>
            {status.models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
                {m.description ? ` — ${m.description}` : ""}
              </option>
            ))}
          </select>
        </div>
      ))}
    </div>
  );
}

function CliCard({ engine, status, active, agentModels, onChange }: {
  engine: Exclude<EngineId, "api">;
  status: CliEngineStatus;
  active: boolean;
  agentModels: Record<EngineTier, string>;
  onChange: (refresh?: boolean) => Promise<void>;
}) {
  const meta = META[engine];
  const [connecting, setConnecting] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  async function act(label: string, fn: () => Promise<unknown>, ok?: string) {
    setBusy(label);
    try {
      await fn();
      if (ok) toast.success(ok);
      await onChange(true);
    } catch (err) {
      toast.error(errText(err, "Something went wrong."));
    } finally {
      setBusy(null);
    }
  }

  const limits = status.limits;
  return (
    <div className="rounded-xl border p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex items-center gap-2 font-medium">
            <Sparkles className="size-4 text-muted-foreground" /> {meta.name}
            {active && <Badge>Active</Badge>}
          </p>
          <p className="mt-0.5 text-sm text-muted-foreground">
            {!status.installed
              ? "The CLI isn't installed on the server (rebuild the backend image)."
              : status.logged_in && status.account
                ? `Connected as ${status.account.email ?? "your account"}${status.account.plan ? ` · ${status.account.plan}` : ""}`
                : `Use your ${meta.plan} subscription. No API key needed.`}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {status.logged_in ? (
            <>
              {!active && (
                <Button size="sm" disabled={busy !== null} onClick={() => void act("use", () => api("/api/engines/active", { method: "PUT", body: JSON.stringify({ engine }) }), `Agents now run on your ${meta.name}`)}>
                  Use for agents
                </Button>
              )}
              <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => void act("logout", () => api(`/api/engines/${engine}/logout`, { method: "POST" }), "Disconnected")}>
                <LogOut className="size-4" /> Disconnect
              </Button>
            </>
          ) : (
            <Button size="sm" disabled={!status.installed} onClick={() => setConnecting(true)}>
              Connect
            </Button>
          )}
        </div>
      </div>

      {status.error && <p className="mt-3 text-sm text-destructive">{status.error}</p>}

      {status.logged_in && (
        <div className="mt-4 space-y-4">
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <p className="text-sm font-medium">Plan usage</p>
              {engine === "claude-cli" && (
                <Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => void act("limits", () => api("/api/engines/claude-cli/limits/refresh", { method: "POST" }))}>
                  {busy === "limits" ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />} Check now
                </Button>
              )}
            </div>
            {limits?.windows.length ? (
              <>
                {limits.windows.map((w) => (
                  <UsageBar key={w.key} label={w.label} used={w.used_percent} resetsAt={w.resets_at} />
                ))}
                <p className="text-xs text-muted-foreground">
                  {limits.status === "limited" || limits.status === "rejected" ? "Limit reached: agents will wait until it resets. " : ""}
                  {limits.credits ? `Extra credits: ${limits.credits}. ` : ""}
                  Updated {ago(limits.updated_at)}.
                </p>
              </>
            ) : (
              <p className="text-sm text-muted-foreground">
                {engine === "claude-cli" ? "No usage reported yet. It updates after each agent reply, or click Check now." : "Usage isn't available right now."}
              </p>
            )}
          </div>

          <div>
            <p className="text-sm font-medium">Models</p>
            <p className="mb-2 text-xs text-muted-foreground">
              {status.models.length} available on your plan
              {status.unavailable_models.length ? ` · not on your plan: ${status.unavailable_models.map((m) => m.name).join(", ")}` : ""}
            </p>
            <TierModels engine={engine} status={status} agentModels={agentModels} onSaved={() => void onChange()} />
          </div>
        </div>
      )}

      {connecting && (
        <ConnectDialog
          engine={engine}
          onClose={() => setConnecting(false)}
          onConnected={() => {
            setConnecting(false);
            toast.success(`${meta.name} connected`);
            void onChange(true);
          }}
        />
      )}
    </div>
  );
}

const ENGINE_LABEL: Record<EngineId, string> = { "claude-cli": "Claude plan", "codex-cli": "ChatGPT plan", api: "Claude API key" };

/** What happens when the active plan runs low: switch to a fallback engine, or pause scheduled work. */
function PlanGuardForm({ data, onSaved }: { data: EnginesOverview; onSaved: () => Promise<void> }) {
  const [form, setForm] = useState<GuardSettings>(data.guard);
  const [saving, setSaving] = useState(false);
  const options = (["claude-cli", "codex-cli", "api"] as EngineId[]).filter((e) => e !== data.active);
  const usable = (e: EngineId) => (e === "api" ? data.engines.api.configured : data.engines[e].logged_in);
  const dirty = JSON.stringify(form) !== JSON.stringify(data.guard);

  function setFallback(i: number, value: string) {
    const next = [...form.fallback];
    if (value) next[i] = value as EngineId;
    else next.splice(i);
    setForm({ ...form, fallback: next.filter((e, idx) => e && next.indexOf(e) === idx) });
  }

  async function save() {
    setSaving(true);
    try {
      await api("/api/engines/guard", { method: "PUT", body: JSON.stringify(form) });
      toast.success("Saved");
      await onSaved();
    } catch (err) {
      toast.error(errText(err, "Couldn't save."));
    } finally {
      setSaving(false);
    }
  }

  const pct = (key: "warn_percent" | "hold_percent" | "switch_percent", label: string, hint: string) => (
    <div>
      <Label htmlFor={`guard-${key}`} className="text-xs text-muted-foreground">
        {label}
      </Label>
      <div className="mt-1 flex items-center gap-1.5">
        <Input
          id={`guard-${key}`}
          type="number"
          min={10}
          max={100}
          className="w-20 tabular-nums"
          value={form[key]}
          onChange={(e) => setForm({ ...form, [key]: Number(e.target.value) })}
        />
        <span className="text-sm text-muted-foreground">%</span>
      </div>
      <p className="mt-1 text-xs text-muted-foreground">{hint}</p>
    </div>
  );

  if (data.active === "api") return null;
  return (
    <div className="rounded-xl border p-4">
      <p className="font-medium">When your {ENGINE_LABEL[data.active]} runs low</p>
      <p className="mt-0.5 text-sm text-muted-foreground">Agents can switch to another engine until the limit resets, or pause scheduled work so chats keep working.</p>
      <div className="mt-4 grid gap-3 sm:grid-cols-2">
        {[0, 1].map((i) => (
          <div key={i}>
            <Label htmlFor={`fallback-${i}`} className="text-xs text-muted-foreground">
              {i === 0 ? "Switch to" : "If that's unavailable too"}
            </Label>
            <select
              id={`fallback-${i}`}
              className={`${selectClass} mt-1`}
              value={form.fallback[i] ?? ""}
              disabled={i === 1 && !form.fallback[0]}
              onChange={(e) => setFallback(i, e.target.value)}
            >
              <option value="">{i === 0 ? "Nothing: pause scheduled work" : "Nothing"}</option>
              {options
                .filter((e) => i === 0 || e !== form.fallback[0])
                .map((e) => (
                  <option key={e} value={e}>
                    {ENGINE_LABEL[e]}
                    {usable(e) ? "" : " (not connected)"}
                  </option>
                ))}
            </select>
          </div>
        ))}
      </div>
      <div className="mt-4 grid gap-4 sm:grid-cols-3">
        {pct("warn_percent", "Alert me at", "A notice in the alerts bell.")}
        {pct("hold_percent", "Pause heartbeats and duties at", "Only when there's no fallback.")}
        {pct("switch_percent", "Switch to the fallback at", "Also when the plan is out.")}
      </div>
      <div className="mt-4 flex justify-end">
        <Button size="sm" disabled={!dirty || saving} onClick={() => void save()}>
          {saving ? <Loader2 className="size-4 animate-spin" /> : null} Save
        </Button>
      </div>
    </div>
  );
}

/** Settings → AI engine: which engine runs the agents, subscription sign-in, plan usage, models. Admin only. */
export function AIEngines() {
  const { data, error, mutate } = useSWR<EnginesOverview>("/api/engines");
  const [refreshing, setRefreshing] = useState(false);

  async function reload(refresh = false) {
    if (!refresh) {
      await mutate();
      return;
    }
    setRefreshing(true);
    try {
      await mutate(await api<EnginesOverview>("/api/engines?refresh=true"), { revalidate: false });
    } catch (err) {
      toast.error(errText(err, "Couldn't refresh."));
    } finally {
      setRefreshing(false);
    }
  }

  if (error) return <p className="text-sm text-destructive">Couldn&rsquo;t load the AI engines.</p>;
  if (!data) return <Skeleton className="h-56 w-full" />;
  if (data.client)
    return (
      <div className="rounded-xl border p-4">
        <p className="flex items-center gap-2 font-medium">
          <KeyRound className="size-4 text-muted-foreground" /> This company&rsquo;s own Anthropic API key <Badge>Active</Badge>
        </p>
        <p className="mt-1 flex items-center gap-1 text-sm text-muted-foreground">
          {data.engines.api.configured ? <CheckCircle2 className="size-3.5" style={{ color: "var(--status-good)" }} /> : <MinusCircle className="size-3.5" />}
          {data.engines.api.configured ? `Key ${data.key_env} is set in .env.` : `Add ${data.key_env ?? "its key variable"} to .env, then restart the api and worker.`}
        </p>
        <p className="mt-2 text-xs text-muted-foreground">
          Client companies always run on their own key and are billed to it. Your Claude/ChatGPT subscriptions are only for your own company.
        </p>
      </div>
    );
  const api_ = data.engines.api;
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">Agents, chats, heartbeats and duties all use the active engine.</p>
        <Button size="sm" variant="ghost" onClick={() => void reload(true)} disabled={refreshing}>
          {refreshing ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />} Refresh
        </Button>
      </div>

      <CliCard engine="claude-cli" status={data.engines["claude-cli"]} active={data.active === "claude-cli"} agentModels={data.agent_models} onChange={reload} />
      <CliCard engine="codex-cli" status={data.engines["codex-cli"]} active={data.active === "codex-cli"} agentModels={data.agent_models} onChange={reload} />
      <PlanGuardForm key={`${data.active}:${JSON.stringify(data.guard)}`} data={data} onSaved={() => reload()} />

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border p-4">
        <div>
          <p className="flex items-center gap-2 font-medium">
            <KeyRound className="size-4 text-muted-foreground" /> Claude API key
            {data.active === "api" && <Badge>Active</Badge>}
          </p>
          <p className="mt-0.5 flex items-center gap-1 text-sm text-muted-foreground">
            {api_.configured ? <CheckCircle2 className="size-3.5" style={{ color: "var(--status-good)" }} /> : <MinusCircle className="size-3.5" />}
            {api_.configured ? "Key set in .env · pay per token, tracked on the Budget page" : "No valid ANTHROPIC_API_KEY in .env"}
          </p>
        </div>
        {data.active !== "api" && (
          <Button
            size="sm"
            variant="outline"
            disabled={!api_.configured}
            onClick={() =>
              void api("/api/engines/active", { method: "PUT", body: JSON.stringify({ engine: "api" }) })
                .then(() => reload())
                .then(() => toast.success("Agents now run on the API key"))
                .catch((err) => toast.error(errText(err, "Couldn't switch.")))
            }
          >
            Use for agents
          </Button>
        )}
      </div>
    </div>
  );
}
