/** Human-readable text for the 5-field cron schedules agents use (IST). Falls back to the raw expression. */

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

const pad = (n: string) => n.padStart(2, "0");

export function describeCron(expr: string | null | undefined): string {
  if (!expr) return "On demand";
  const parts = expr.trim().split(/\s+/);
  if (parts.length !== 5) return expr;
  const [min, hour, dom, mon, dow] = parts as [string, string, string, string, string];
  if (dom !== "*" || mon !== "*" || !/^\d+$/.test(min)) return expr;

  let when: string;
  const range = hour.match(/^(\d+)-(\d+)\/(\d+)$/);
  if (/^\d+$/.test(hour)) when = `${pad(hour)}:${pad(min)}`;
  else if (range) when = `every ${range[3]}h, ${pad(range[1]!)}:${pad(min)}–${pad(range[2]!)}:${pad(min)}`;
  else if (/^\*\/(\d+)$/.test(hour)) when = `every ${hour.slice(2)}h`;
  else if (hour === "*") when = `hourly at :${pad(min)}`;
  else return expr;

  if (dow === "*") return /^\d/.test(when) ? `Daily ${when}` : when[0]!.toUpperCase() + when.slice(1);
  const days = dow.split(",").map((d) => (/^\d$/.test(d) ? DAYS[Number(d) % 7] : d));
  if (days.some((d) => d === undefined)) return expr;
  return `${days.join(", ")} ${when}`;
}
