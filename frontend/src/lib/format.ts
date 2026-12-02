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


/** Download format for a deliverable kind: PowerPoint for decks, Excel for datasets, Word otherwise. */
export function downloadFormat(kind: string | undefined): { format: string; label: string } {
  if (kind === "slides") return { format: "pptx", label: "PowerPoint" };
  if (kind === "dataset") return { format: "xlsx", label: "Excel" };
  return { format: "docx", label: "Word" };
}

/** Markdown -> plain one-line text for previews: "**Brief:** see [list](u)" -> "Brief: see list". Keeps snake_case. */
export function plainText(md: string | null | undefined): string {
  return (md ?? "")
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/^\s*\|?[\s:|-]+\|?\s*$/gm, " ")
    .replace(/^\s{0,3}(?:#{1,6}|>|[-*+]|\d+\.)\s+/gm, "")
    .replace(/(\*\*|__|~~)(.+?)\1/g, "$2")
    .replace(/(^|[\s(])\*(\S[^*\n]*?)\*(?=[\s).,!?:;]|$)/gm, "$1$2")
    .replace(/`([^`\n]*)`/g, "$1")
    .replace(/\|/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}
