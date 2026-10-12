/** "$12.34"; small amounts keep more decimals. */
export function usd(value: number, digits?: number): string {
  const d = digits ?? (value !== 0 && Math.abs(value) < 0.1 ? 4 : 2);
  return `$${value.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d })}`;
}

/** 1234 -> "1.2K", 2_500_000 -> "2.5M". */
export function compact(value: number): string {
  return Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(value);
}

/** "5 min ago" style relative time. */
export function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}
