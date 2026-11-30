"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useAgents, useModels, useToolCatalog } from "@/hooks/use-agents";
import { describeCron } from "@/lib/cron";
import type { AgentSpec } from "@/lib/types";
import { cn } from "@/lib/utils";

export const selectClass =
  "h-9 w-full rounded-lg border border-input bg-transparent px-2.5 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50 dark:bg-input/30";

const EFFECT_LABEL = { read: "read", write: "internal", external: "needs approval", app: "connected app" } as const;

export const EMPTY_SPEC: AgentSpec = {
  name: "",
  title: "",
  role_description: "",
  system_prompt: "",
  model: "worker",
  tools: ["web_search", "web_fetch", "task_update", "task_comment", "task_list", "save_deliverable", "ask_board"],
  heartbeat_cron: null,
  monthly_budget_usd: 10,
  manager_id: null,
  avatar: "🤖",
};

/** Edit an agent spec (new agent, hire edits). `selfId` hides the agent itself from the manager list. */
export function AgentForm({
  initial,
  selfId,
  submitLabel,
  busy,
  onSubmit,
  onCancel,
}: {
  initial: AgentSpec;
  selfId?: number;
  submitLabel: string;
  busy?: boolean;
  onSubmit: (spec: AgentSpec) => void;
  onCancel?: () => void;
}) {
  const [spec, setSpec] = useState<AgentSpec>(initial);
  const { data: agents } = useAgents();
  const { data: tools } = useToolCatalog();
  const { data: models } = useModels();
  const set = <K extends keyof AgentSpec>(key: K, value: AgentSpec[K]) => setSpec((s) => ({ ...s, [key]: value }));
  const tierOf = (model: string) => models?.find((m) => m.model === model)?.tier ?? model;

  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit({ ...spec, heartbeat_cron: spec.heartbeat_cron?.trim() || null });
      }}
    >
      <div className="grid gap-4 sm:grid-cols-[4rem_1fr_1fr]">
        <div className="space-y-1.5">
          <Label htmlFor="avatar">Icon</Label>
          <Input id="avatar" value={spec.avatar ?? ""} maxLength={4} onChange={(e) => set("avatar", e.target.value)} className="text-center" />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="name">Name</Label>
          <Input id="name" required minLength={2} value={spec.name} onChange={(e) => set("name", e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="title">Title</Label>
          <Input id="title" value={spec.title} onChange={(e) => set("title", e.target.value)} />
        </div>
      </div>

      <div className="space-y-1.5">
        <Label htmlFor="role">What it&rsquo;s for</Label>
        <Input id="role" value={spec.role_description} onChange={(e) => set("role_description", e.target.value)} />
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="model">Model</Label>
          <select id="model" className={selectClass} value={tierOf(spec.model)} onChange={(e) => set("model", e.target.value)}>
            {(models ?? []).map((m) => (
              <option key={m.tier} value={m.tier}>
                {m.label} ({m.model})
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="manager">Reports to</Label>
          <select
            id="manager"
            className={selectClass}
            value={spec.manager_id ?? ""}
            onChange={(e) => set("manager_id", e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">The Board (you)</option>
            {(agents ?? [])
              .filter((a) => a.id !== selfId)
              .map((a) => (
                <option key={a.id} value={a.id}>
                  {a.avatar} {a.name}
                </option>
              ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="cron">Heartbeat (cron, IST)</Label>
          <Input
            id="cron"
            placeholder="e.g. 0 9 * * *  (empty = on demand)"
            value={spec.heartbeat_cron ?? ""}
            onChange={(e) => set("heartbeat_cron", e.target.value)}
          />
          <p className="text-xs text-muted-foreground">{describeCron(spec.heartbeat_cron)}</p>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="budget">Monthly budget (USD)</Label>
          <Input
            id="budget"
            type="number"
            min={0}
            step="0.5"
            value={spec.monthly_budget_usd}
            onChange={(e) => set("monthly_budget_usd", Number(e.target.value))}
          />
        </div>
      </div>

      <div className="space-y-1.5">
        <Label>Tools</Label>
        <div className="grid max-h-48 gap-1 overflow-y-auto rounded-lg border p-2 sm:grid-cols-2">
          {(tools ?? []).map((t) => (
            <label key={t.name} className="flex cursor-pointer items-start gap-2 rounded-md px-1.5 py-1 text-sm hover:bg-muted" title={t.description}>
              <input
                type="checkbox"
                className="mt-1"
                checked={spec.tools.includes(t.name)}
                onChange={(e) => set("tools", e.target.checked ? [...spec.tools, t.name] : spec.tools.filter((x) => x !== t.name))}
              />
              <span className="min-w-0">
                <span className="font-mono text-xs">{t.name}</span>{" "}
                <span className={cn("text-[11px] text-muted-foreground", t.side_effect === "external" && "font-medium text-foreground")}>
                  · {EFFECT_LABEL[t.side_effect]}
                </span>
              </span>
            </label>
          ))}
        </div>
      </div>

      <div className="space-y-1.5">
        <Label htmlFor="prompt">Instructions (system prompt)</Label>
        <Textarea
          id="prompt"
          required
          minLength={20}
          rows={8}
          value={spec.system_prompt}
          onChange={(e) => set("system_prompt", e.target.value)}
          placeholder="Role, inputs, outputs, quality bar, when to escalate."
          className="font-mono text-xs"
        />
      </div>

      <div className="flex justify-end gap-2">
        {onCancel && (
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <Button type="submit" disabled={busy}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}
