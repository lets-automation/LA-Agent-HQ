/** Spend meter: series blue under 75%, warning from 75%, critical when used up. Pair with a text label. */
export function Meter({ spent, limit }: { spent: number; limit: number | null }) {
  if (!limit) return <span className="text-xs text-muted-foreground">No limit</span>;
  const pct = Math.min(spent / limit, 1);
  const color = spent >= limit ? "var(--status-critical)" : pct >= 0.75 ? "var(--status-warning)" : "var(--chart-series)";
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted" role="meter" aria-valuenow={spent} aria-valuemax={limit} aria-label="Budget used">
      <div className="h-full rounded-full" style={{ width: `${pct * 100}%`, background: color }} />
    </div>
  );
}
