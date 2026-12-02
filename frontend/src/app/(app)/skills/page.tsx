"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { useState } from "react";
import useSWR from "swr";
import { FlaskConical, Loader2, Plus, RotateCcw, Sparkles, X } from "lucide-react";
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
import { Textarea } from "@/components/ui/textarea";
import { useAgents } from "@/hooks/use-agents";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { SkillResult, SkillRow, SkillTestInput } from "@/lib/types";

function errText(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

function Editor({ skill, canEdit, onSaved }: { skill: SkillRow; canEdit: boolean; onSaved: () => Promise<unknown> }) {
  const { data: agents } = useAgents();
  const [name, setName] = useState(skill.name);
  const [description, setDescription] = useState(skill.description);
  const [instructions, setInstructions] = useState(skill.instructions ?? "");
  const [inputs, setInputs] = useState<SkillTestInput[]>(skill.test_inputs ?? []);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testAgent, setTestAgent] = useState(String(skill.agents[0]?.id ?? ""));
  const [results, setResults] = useState<SkillResult[]>(skill.last_results ?? []);
  const dirty =
    name !== skill.name ||
    description !== skill.description ||
    instructions !== (skill.instructions ?? "") ||
    JSON.stringify(inputs) !== JSON.stringify(skill.test_inputs ?? []);
  const attached = new Set(skill.agents.map((a) => a.id));

  async function save() {
    setSaving(true);
    try {
      await api(`/api/skills/${skill.id}`, { method: "PATCH", body: JSON.stringify({ name, description, instructions, test_inputs: inputs, note }) });
      setNote("");
      toast.success("Saved as a new version");
      await onSaved();
    } catch (err) {
      toast.error(errText(err, "Couldn't save."));
    } finally {
      setSaving(false);
    }
  }

  async function act(fn: () => Promise<unknown>, ok: string) {
    try {
      await fn();
      toast.success(ok);
      await onSaved();
    } catch (err) {
      toast.error(errText(err, "Something went wrong."));
    }
  }

  async function runTests() {
    setTesting(true);
    try {
      const r = await api<{ results: SkillResult[] }>(`/api/skills/${skill.id}/test`, {
        method: "POST",
        body: JSON.stringify({ agent_id: testAgent ? Number(testAgent) : null }),
      });
      setResults(r.results);
    } catch (err) {
      toast.error(errText(err, "The test didn't run."));
    } finally {
      setTesting(false);
    }
  }

  return (
    <div className="space-y-5">
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <Label htmlFor="sk-name">Name</Label>
          <Input id="sk-name" value={name} disabled={!canEdit} onChange={(e) => setName(e.target.value)} />
        </div>
        <div>
          <Label htmlFor="sk-desc">What it&rsquo;s for</Label>
          <Input id="sk-desc" value={description} disabled={!canEdit} onChange={(e) => setDescription(e.target.value)} />
        </div>
      </div>
      <div>
        <Label htmlFor="sk-instr">Instructions</Label>
        <Textarea id="sk-instr" rows={10} className="mt-1 font-mono text-sm" value={instructions} disabled={!canEdit} onChange={(e) => setInstructions(e.target.value)} />
      </div>

      <div>
        <p className="text-sm font-medium">Test inputs</p>
        <p className="text-xs text-muted-foreground">Typical requests this skill should handle. Run them to see the output before agents use a new version.</p>
        <div className="mt-2 space-y-2">
          {inputs.map((t, i) => (
            <div key={i} className="flex gap-2">
              <Input className="w-40" value={t.name} placeholder="Name" disabled={!canEdit} aria-label="Test name" onChange={(e) => setInputs(inputs.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} />
              <Input value={t.input} placeholder="Follow up with Kiran Gems about…" disabled={!canEdit} aria-label="Test input" onChange={(e) => setInputs(inputs.map((x, j) => (j === i ? { ...x, input: e.target.value } : x)))} />
              {canEdit && (
                <Button variant="ghost" size="icon" aria-label="Remove test" onClick={() => setInputs(inputs.filter((_, j) => j !== i))}>
                  <X className="size-4" />
                </Button>
              )}
            </div>
          ))}
          {canEdit && inputs.length < 10 && (
            <Button size="sm" variant="outline" onClick={() => setInputs([...inputs, { name: `Test ${inputs.length + 1}`, input: "" }])}>
              <Plus className="size-4" /> Add test input
            </Button>
          )}
        </div>
      </div>

      {canEdit && (
        <div className="flex flex-wrap items-end justify-end gap-2">
          <Input className="max-w-xs" value={note} placeholder="What changed? (optional)" aria-label="Change note" onChange={(e) => setNote(e.target.value)} />
          <Button disabled={!dirty || saving || instructions.trim().length < 10} onClick={() => void save()}>
            {saving ? <Loader2 className="size-4 animate-spin" /> : null} Save version
          </Button>
        </div>
      )}

      <div className="rounded-xl border p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="flex items-center gap-2 text-sm font-medium">
            <FlaskConical className="size-4 text-muted-foreground" /> Try it
          </p>
          {canEdit && (
            <div className="flex items-center gap-2">
              <select className={`${selectClass} h-8 w-48`} value={testAgent} aria-label="Test as agent" onChange={(e) => setTestAgent(e.target.value)}>
                <option value="">As a generic agent</option>
                {(agents ?? []).filter((a) => a.status !== "terminated").map((a) => (
                  <option key={a.id} value={a.id}>
                    As {a.name}
                  </option>
                ))}
              </select>
              <Button size="sm" disabled={testing || dirty || !(skill.test_inputs ?? []).length} onClick={() => void runTests()} title={dirty ? "Save first" : undefined}>
                {testing ? <Loader2 className="size-4 animate-spin" /> : null} Run tests
              </Button>
            </div>
          )}
        </div>
        {results.length === 0 ? (
          <p className="mt-2 text-sm text-muted-foreground">No results yet. Tests use your AI engine (up to 5 per run).</p>
        ) : (
          <div className="mt-3 space-y-3">
            {results.map((r) => (
              <div key={r.name}>
                <p className="text-xs text-muted-foreground">
                  {r.name}
                  {r.agent ? ` · as ${r.agent}` : ""} · {ago(r.at)}
                </p>
                {r.error ? <p className="text-sm text-destructive">{r.error}</p> : <pre className="mt-1 rounded-lg bg-muted p-3 text-sm whitespace-pre-wrap">{r.output}</pre>}
              </div>
            ))}
          </div>
        )}
      </div>

      <label className="flex items-center justify-between gap-3 rounded-xl border p-3 text-sm">
        <span>
          <span className="block font-medium">Company style guide</span>
          <span className="block text-xs text-muted-foreground">Apply to every agent automatically (brand voice, languages, formats), without ticking each one.</span>
        </span>
        <Switch
          checked={!!skill.company_wide}
          disabled={!canEdit || skill.archived}
          aria-label="Company style guide"
          onCheckedChange={(on) => void act(() => api(`/api/skills/${skill.id}`, { method: "PATCH", body: JSON.stringify({ company_wide: on }) }), on ? "Now applies to every agent" : "No longer company-wide")}
        />
      </label>

      <div className="grid gap-4 md:grid-cols-2">
        <div>
          <p className="text-sm font-medium">Agents with this skill{skill.company_wide ? " (and everyone, as the style guide)" : ""}</p>
          <div className="mt-2 space-y-1">
            {(agents ?? []).filter((a) => a.status !== "terminated").map((a) => (
              <label key={a.id} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  className="size-4 accent-current"
                  checked={attached.has(a.id)}
                  disabled={!canEdit || skill.archived}
                  onChange={(e) => {
                    const next = new Set(attached);
                    if (e.target.checked) next.add(a.id);
                    else next.delete(a.id);
                    void act(() => api(`/api/skills/${skill.id}/agents`, { method: "PUT", body: JSON.stringify({ agent_ids: [...next] }) }), e.target.checked ? `Added to ${a.name}` : `Removed from ${a.name}`);
                  }}
                />
                {a.avatar} {a.name}
              </label>
            ))}
          </div>
        </div>
        <div>
          <p className="text-sm font-medium">Versions</p>
          <ol className="mt-2 space-y-1 text-sm">
            {(skill.versions ?? []).map((v) => (
              <li key={v.version} className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate">
                  v{v.version}
                  {v.version === skill.version && <span className="ml-1 text-xs text-muted-foreground">current</span>} ·{" "}
                  <span className="text-muted-foreground">{v.note || "edited"} · {ago(v.created_at)}</span>
                </span>
                {canEdit && v.version !== skill.version && (
                  <Button size="sm" variant="ghost" onClick={() => void act(() => api(`/api/skills/${skill.id}/versions/${v.version}/restore`, { method: "POST" }), `Restored v${v.version}`)}>
                    <RotateCcw className="size-3.5" /> Restore
                  </Button>
                )}
              </li>
            ))}
          </ol>
        </div>
      </div>

      {canEdit && (
        <div className="flex justify-end">
          <Button variant="outline" size="sm" onClick={() => void act(() => api(`/api/skills/${skill.id}`, { method: "PATCH", body: JSON.stringify({ archived: !skill.archived }) }), skill.archived ? "Skill restored" : "Skill archived")}>
            {skill.archived ? "Restore skill" : "Archive skill"}
          </Button>
        </div>
      )}
    </div>
  );
}

export default function SkillsPage() {
  usePageTitle("Skills");
  const me = useMe();
  const isAdmin = me.role === "admin";
  const { data: skills, mutate, error: skillsError } = useSWR<SkillRow[]>("/api/skills");
  const [selected, setSelected] = useState<number | null>(null);
  const current = selected ?? skills?.[0]?.id ?? null;
  const { data: detail, mutate: refresh, error: detailError } = useSWR<SkillRow>(current ? `/api/skills/${current}` : null);
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState({ name: "", description: "", instructions: "" });

  async function create() {
    try {
      const s = await api<SkillRow>("/api/skills", { method: "POST", body: JSON.stringify({ ...draft, test_inputs: [] }) });
      toast.success("Skill created");
      setCreating(false);
      setDraft({ name: "", description: "", instructions: "" });
      await mutate();
      setSelected(s.id);
    } catch (err) {
      toast.error(errText(err, "Couldn't create the skill."));
    }
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-4 md:p-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Skills</h1>
          <p className="text-sm text-muted-foreground">Reusable instructions you give to agents. Every change is a version you can test and roll back.</p>
        </div>
        {isAdmin && (
          <Button onClick={() => setCreating(true)}>
            <Plus /> New skill
          </Button>
        )}
      </div>

      {!skills && skillsError ? (
        <LoadError error={skillsError} onRetry={() => void mutate()} />
        ) : !skills ? (
        <Skeleton className="h-64 w-full" />
      ) : skills.length === 0 ? (
        <EmptyState icon={Sparkles} title="No skills yet" description='For example "Gujarati WhatsApp follow-up", "Proposal format" or "How we price chatbots".' />
      ) : (
        <div className="grid gap-6 md:grid-cols-[16rem_1fr]">
          <nav className="space-y-1" aria-label="Skills">
            {skills.map((s) => (
              <button
                key={s.id}
                type="button"
                onClick={() => setSelected(s.id)}
                className={cn("w-full rounded-lg px-3 py-2 text-left text-sm hover:bg-muted", current === s.id && "bg-muted")}
                aria-current={current === s.id ? "page" : undefined}
              >
                <span className="flex items-center gap-2 font-medium">
                  {s.name}
                  {s.archived && <Badge variant="secondary">Archived</Badge>}
                  {s.company_wide && !s.archived && <Badge variant="outline">Everyone</Badge>}
                </span>
                <span className="block truncate text-xs text-muted-foreground">
                  v{s.version} · {s.agents.length ? s.agents.map((a) => a.name).join(", ") : "no agents"}
                </span>
              </button>
            ))}
          </nav>
          <div className="min-w-0 rounded-2xl border p-5">
            {detail && detail.id === current ? <Editor key={`${detail.id}:${detail.version}`} /* toggles read the prop, so unsaved text survives them */ skill={detail} canEdit={isAdmin} onSaved={() => Promise.all([refresh(), mutate()])} /> : detailError && !detail ? <LoadError error={detailError} what="this skill" onRetry={() => void refresh()} /> : <Skeleton className="h-64 w-full" />}
          </div>
        </div>
      )}

      <Dialog open={creating} onOpenChange={(o) => !o && setCreating(false)}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>New skill</DialogTitle>
            <DialogDescription>Write it like a short how-to the agent follows whenever it applies.</DialogDescription>
          </DialogHeader>
          <div className="grid gap-3">
            <div>
              <Label htmlFor="new-sk-name">Name</Label>
              <Input id="new-sk-name" value={draft.name} placeholder="Gujarati WhatsApp follow-up" onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
            </div>
            <div>
              <Label htmlFor="new-sk-desc">What it&rsquo;s for</Label>
              <Input id="new-sk-desc" value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
            </div>
            <div>
              <Label htmlFor="new-sk-instr">Instructions</Label>
              <Textarea
                id="new-sk-instr"
                rows={8}
                className="font-mono text-sm"
                value={draft.instructions}
                placeholder={"Write in simple Gujarati.\nMax 3 short lines.\nMention one specific thing about their business.\nEnd with one easy question."}
                onChange={(e) => setDraft({ ...draft, instructions: e.target.value })}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button disabled={draft.name.trim().length < 2 || draft.instructions.trim().length < 10} onClick={() => void create()}>
              Create
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
