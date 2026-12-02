import { cn } from "@/lib/utils";

function hue(text: string): number {
  let h = 0;
  for (const ch of text) h = (h * 31 + ch.charCodeAt(0)) % 360;
  return h;
}

/** A connected app's icon: its initial on a gradient picked from its name (each app gets its own, stable colour). */
export function AppTile({ name, size = "md", className }: { name: string; size?: "sm" | "md" | "lg"; className?: string }) {
  const h = hue(name.toLowerCase());
  const dims = { sm: "size-9 text-sm rounded-lg", md: "size-11 text-base rounded-xl", lg: "size-16 text-2xl rounded-2xl" }[size];
  return (
    <span
      aria-hidden
      className={cn("flex shrink-0 items-center justify-center font-semibold text-white shadow-sm", dims, className)}
      style={{ background: `linear-gradient(135deg, oklch(0.68 0.16 ${h}), oklch(0.5 0.18 ${(h + 50) % 360}))` }}
    >
      {name.trim().charAt(0).toUpperCase() || "?"}
    </span>
  );
}

/** "create_draft" → "Create draft" (the raw name stays visible next to it). */
export function prettyTool(name: string): string {
  const words = name.replace(/[_-]+/g, " ").replace(/([a-z])([A-Z])/g, "$1 $2").trim().toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Suggested name and short name from an MCP address: gmailmcp.googleapis.com → "Gmail" / "gmail". */
export function suggestFromUrl(url: string): { label: string; slug: string } {
  try {
    const host = new URL(url).hostname.replace(/^(www|api|mcp)\./, "");
    const first = host.split(".")[0].replace(/mcp$|^mcp|api$/g, "") || host.split(".")[0];
    const slug = first.toLowerCase().replace(/[^a-z0-9_]/g, "").replace(/^[^a-z]+/, "").slice(0, 30) || "app";
    return { label: slug.charAt(0).toUpperCase() + slug.slice(1), slug };
  } catch {
    return { label: "", slug: "" };
  }
}
