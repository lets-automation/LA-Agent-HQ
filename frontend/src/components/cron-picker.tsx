"use client";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { describeCron } from "@/lib/cron";

export type CronPreset = { label: string; cron: string };

export const HEARTBEAT_PRESETS: CronPreset[] = [
  { label: "Every hour, 9–7 on weekdays", cron: "0 9-19 * * 1-5" },
  { label: "Every weekday 09:00", cron: "0 9 * * 1-5" },
  { label: "Every day 09:00", cron: "0 9 * * *" },
  { label: "Only when asked", cron: "" },
];

/** A schedule in plain words: preset buttons first; the cron expression only under "Advanced". Times are IST. */
export function CronPicker({ id, label, value, onChange, presets, emptyText }: {
  id: string;
  label: string;
  value: string;
  onChange: (cron: string) => void;
  presets: CronPreset[];
  emptyText: string;
}) {
  const custom = value.trim() !== "" && !presets.some((p) => p.cron === value);
  return (
    <div className="space-y-1.5">
      <Label>{label}</Label>
      <div className="flex flex-wrap gap-1.5">
        {presets.map((p) => (
          <Button key={p.label} type="button" size="sm" variant={value === p.cron ? "secondary" : "outline"} aria-pressed={value === p.cron} onClick={() => onChange(p.cron)}>
            {p.label}
          </Button>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">{value.trim() ? describeCron(value) : emptyText}</p>
      <details className="text-xs text-muted-foreground" open={custom}>
        <summary className="cursor-pointer select-none">Advanced: custom schedule (cron, IST)</summary>
        <Input id={id} className="mt-1.5 font-mono" value={value} onChange={(e) => onChange(e.target.value)} placeholder="0 9 * * 1-5" aria-label={`${label} (cron)`} />
      </details>
    </div>
  );
}
