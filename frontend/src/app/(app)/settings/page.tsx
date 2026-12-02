"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { ConfirmButton } from "@/components/confirm-button";
import { useState, useSyncExternalStore } from "react";
import useSWR from "swr";
import { CheckCircle2, CirclePause, CirclePlay, MinusCircle, Plus, UserCheck, UserX } from "lucide-react";
import { toast } from "sonner";
import { LoadError } from "@/components/load-error";
import { selectClass } from "@/components/agents/agent-form";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { AIEngines } from "@/components/settings/ai-engines";
import { PluginsPanel } from "@/components/settings/plugins-panel";
import { Companies } from "@/components/settings/companies";
import { SystemHealth } from "@/components/settings/system-health";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import type { Company, SystemInfo, UserRow } from "@/lib/types";

const LLM_BACKEND_LABEL: Record<string, string> = {
  api: "Claude API (API key)",
  "claude-cli": "Claude plan (Claude Code CLI)",
  "codex-cli": "ChatGPT plan (Codex CLI)",
};

function Section({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-2xl border p-5">
      <h2 className="font-medium">{title}</h2>
      {description && <p className="mt-0.5 text-sm text-muted-foreground">{description}</p>}
      <div className="mt-4">{children}</div>
    </section>
  );
}

function CompanyForm({ company, onSaved, disabled }: { company: Company; onSaved: () => void; disabled: boolean }) {
  const [name, setName] = useState(company.name);
  const [mission, setMission] = useState(company.mission);
  const [budget, setBudget] = useState(String(company.monthly_budget_usd));
  const [allow, setAllow] = useState(company.http_allowlist.join("\n"));
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      await api("/api/company", {
        method: "PATCH",
        body: JSON.stringify({
          name,
          mission,
          monthly_budget_usd: Number(budget),
          http_allowlist: allow
            .split(/[\s,]+/)
            .map((d) => d.trim())
            .filter(Boolean),
        }),
      });
      toast.success("Settings saved.");
      onSaved();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't save settings.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <fieldset disabled={disabled} className="flex flex-col gap-4">
        <div className="grid gap-4 sm:grid-cols-[1fr_12rem]">
          <div className="space-y-1.5">
            <Label htmlFor="co-name">Company name</Label>
            <Input id="co-name" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="co-budget">Monthly AI budget (USD)</Label>
            <Input id="co-budget" type="number" min={0} step="1" value={budget} onChange={(e) => setBudget(e.target.value)} />
          </div>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="co-mission">Mission (every agent sees this)</Label>
          <Textarea id="co-mission" rows={3} value={mission} onChange={(e) => setMission(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="co-allow">HTTP allowlist — domains agents may call with http_request (each call still needs approval)</Label>
          <Textarea id="co-allow" rows={3} value={allow} onChange={(e) => setAllow(e.target.value)} placeholder="api.example.com" className="font-mono text-xs" />
        </div>
      </fieldset>
      {!disabled && (
        <div className="flex justify-end">
          <Button type="submit" disabled={busy}>
            Save
          </Button>
        </div>
      )}
    </form>
  );
}

function Users() {
  const me = useMe();
  const { data, mutate, error: dataError } = useSWR<{ users: UserRow[]; max_users: number }>("/api/users");
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ name: "", email: "", password: "", role: "staff" });

  async function patch(u: UserRow, body: object, msg: string) {
    try {
      await api(`/api/users/${u.id}`, { method: "PATCH", body: JSON.stringify(body) });
      toast.success(msg);
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't update the user.");
    }
  }
  async function add() {
    try {
      await api("/api/users", { method: "POST", body: JSON.stringify(form) });
      toast.success(`${form.name} can now sign in.`);
      setAdding(false);
      setForm({ name: "", email: "", password: "", role: "staff" });
      await mutate();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't add the user.");
    }
  }

  if (!data && dataError) return <LoadError error={dataError} onRetry={() => void mutate()} />;

  if (!data) return <Skeleton className="h-32 w-full rounded-xl" />;
  const active = data.users.filter((u) => u.active).length;
  return (
    <>
      <div className="mb-3 flex items-center justify-between">
        <p className="text-sm text-muted-foreground">
          {active} of {data.max_users} seats used
        </p>
        <Button size="sm" onClick={() => setAdding(true)} disabled={active >= data.max_users}>
          <Plus /> Add person
        </Button>
      </div>
      <div className="overflow-x-auto rounded-xl border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Email</TableHead>
              <TableHead>Role</TableHead>
              <TableHead className="text-right">Access</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.users.map((u) => (
              <TableRow key={u.id} className={u.active ? "" : "opacity-60"}>
                <TableCell className="font-medium">{u.name}</TableCell>
                <TableCell>{u.email}</TableCell>
                <TableCell>{u.role === "admin" ? "Admin (Board)" : "Staff"}</TableCell>
                <TableCell className="text-right">
                  {u.id === me.id ? (
                    <span className="text-xs text-muted-foreground">You</span>
                  ) : u.active ? (
                    <ConfirmButton variant="ghost" size="sm" title={`Deactivate ${u.name}?`} description="They are signed out and can’t sign in until you reactivate them. Their chats are kept." confirmLabel="Deactivate" onConfirm={() => patch(u, { active: false }, `${u.name} can no longer sign in.`)}>
                      <UserX /> Deactivate
                    </ConfirmButton>
                  ) : (
                    <Button variant="ghost" size="sm" onClick={() => void patch(u, { active: true }, `${u.name} can sign in again.`)}>
                      <UserCheck /> Reactivate
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <Dialog open={adding} onOpenChange={setAdding}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add a person</DialogTitle>
          </DialogHeader>
          <form
            className="flex flex-col gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              void add();
            }}
          >
            <div className="space-y-1.5">
              <Label htmlFor="u-name">Name</Label>
              <Input id="u-name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="u-email">Email</Label>
              <Input id="u-email" type="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="u-pass">Temporary password (10+ characters)</Label>
              <Input id="u-pass" type="password" minLength={10} required value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="u-role">Role</Label>
              <select id="u-role" className={selectClass} value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
                <option value="staff">Staff — chat, tasks, view everything</option>
                <option value="admin">Admin — also approvals, agents, settings</option>
              </select>
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setAdding(false)}>
                Cancel
              </Button>
              <Button type="submit">Add</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}

// "#plugins" in the address opens the Plugins tab (the app pages link back here). Server render: General.
function subscribeHash(cb: () => void) {
  window.addEventListener("hashchange", cb);
  return () => window.removeEventListener("hashchange", cb);
}

export default function SettingsPage() {
  const hash = useSyncExternalStore(subscribeHash, () => window.location.hash, () => "");
  const [tab, setTab] = useState<string | null>(null);
  usePageTitle("Settings");
  const me = useMe();
  const isAdmin = me.role === "admin";
  const { data: company, mutate, error: companyError } = useSWR<Company>("/api/company");
  const { data: system, error: systemError, mutate: systemReload } = useSWR<SystemInfo>("/api/company/system");
  const [confirmPause, setConfirmPause] = useState(false);

  async function setPaused(paused: boolean) {
    try {
      await mutate(await api<Company>("/api/company", { method: "PATCH", body: JSON.stringify({ paused }) }), { revalidate: false });
      toast.success(paused ? "Company paused. No agent will make AI calls until you resume." : "Company resumed.");
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't change the kill switch.");
    }
  }

  return (
    <div className="mx-auto w-full max-w-4xl space-y-6 px-4 py-6 md:px-8 md:py-10">
      <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>

      <Tabs value={tab ?? (hash === "#plugins" ? "plugins" : "general")} onValueChange={(v) => setTab(String(v))} className="gap-5">
        <TabsList aria-label="Settings sections">
          <TabsTrigger value="general">General</TabsTrigger>
          {isAdmin && <TabsTrigger value="plugins">Plugins</TabsTrigger>}
        </TabsList>
        <TabsContent value="general" keepMounted className="space-y-6">
          <Section title="Kill switch" description="Stops every agent at its next step and blocks all AI calls, schedules and runs.">
            {!company && companyError ? (
              <LoadError error={companyError} onRetry={() => void mutate()} />
              ) : !company ? (
              <Skeleton className="h-10 w-64" />
            ) : (
              <div className="flex flex-wrap items-center gap-3">
                <span className="inline-flex items-center gap-1.5 text-sm font-medium">
                  {company.paused ? (
                    <>
                      <CirclePause className="size-4" style={{ color: "var(--status-critical)" }} /> Company is paused
                    </>
                  ) : (
                    <>
                      <CheckCircle2 className="size-4" style={{ color: "var(--status-good)" }} /> Company is running
                    </>
                  )}
                </span>
                {isAdmin &&
                  (company.paused ? (
                    <Button onClick={() => void setPaused(false)}>
                      <CirclePlay /> Resume everything
                    </Button>
                  ) : (
                    <Button variant="destructive" onClick={() => setConfirmPause(true)}>
                      <CirclePause /> Pause everything
                    </Button>
                  ))}
              </div>
            )}
          </Section>

          <Section title="Company" description={isAdmin ? undefined : "Only an admin can change these."}>
            {company ? <CompanyForm key={JSON.stringify(company)} company={company} onSaved={() => void mutate()} disabled={!isAdmin} /> : <Skeleton className="h-48 w-full" />}
          </Section>

          {isAdmin && (
            <Section title="People" description="Internal users only — there is no public sign-up.">
              <Users />
            </Section>
          )}

          {isAdmin && (
            <Section title="Companies" description="Separate AI offices with isolated data, each on its own API key.">
              <Companies />
            </Section>
          )}

          {isAdmin && (
            <Section title="AI engine" description="Run the agents on your Claude or ChatGPT subscription, or on an API key.">
              <AIEngines />
            </Section>
          )}

          {isAdmin && (
            <Section title="System health" description="Refreshes every 20 seconds.">
              <SystemHealth />
            </Section>
          )}

          <Section title="System" description="Set in .env on the server (restart to change).">
            {!system && systemError ? (
              <LoadError error={systemError} onRetry={() => void systemReload()} />
              ) : !system ? (
              <Skeleton className="h-32 w-full" />
            ) : (
              <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
                {Object.entries(system.models).map(([tier, model]) => (
                  <div key={tier} className="flex justify-between gap-3">
                    <dt className="text-muted-foreground capitalize">{tier} model</dt>
                    <dd className="font-mono text-xs">{model}</dd>
                  </div>
                ))}
                {Object.entries(system.limits).map(([k, v]) => (
                  <div key={k} className="flex justify-between gap-3">
                    <dt className="text-muted-foreground">{k.replaceAll("_", " ").replace(/^max/, "Max")}</dt>
                    <dd className="tabular-nums">{v}</dd>
                  </div>
                ))}
                <div className="flex justify-between gap-3">
                  <dt className="text-muted-foreground">Hires need approval</dt>
                  <dd>{system.auto_approve_hires ? "No (auto-approve)" : "Yes"}</dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt className="text-muted-foreground">AI engine</dt>
                  <dd>{LLM_BACKEND_LABEL[system.llm_backend] ?? system.llm_backend}</dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt className="text-muted-foreground">Agent runs execute in</dt>
                  <dd>{system.run_mode === "worker" ? "Worker container" : "API process"}</dd>
                </div>
                {Object.entries(system.integrations).map(([k, on]) => (
                  <div key={k} className="flex justify-between gap-3">
                    <dt className="text-muted-foreground capitalize">{k.replaceAll("_", " ")}</dt>
                    <dd className="inline-flex items-center gap-1">
                      {on ? <CheckCircle2 className="size-3.5" style={{ color: "var(--status-good)" }} /> : <MinusCircle className="size-3.5 text-muted-foreground" />}
                      {on ? "Connected" : "Not set"}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </Section>
        </TabsContent>
        {isAdmin && (
          <TabsContent value="plugins">
            <PluginsPanel />
          </TabsContent>
        )}
      </Tabs>

      <AlertDialog open={confirmPause} onOpenChange={setConfirmPause}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Pause the whole company?</AlertDialogTitle>
            <AlertDialogDescription>
              Every agent stops at its next step. Heartbeats, duties and chats are blocked until you resume. Nothing is lost.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => void setPaused(true).then(() => setConfirmPause(false))}>
              Pause everything
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
