"use client";

import { useState } from "react";
import { usd } from "@/lib/format";

/** Daily spend for one month: single-series columns, hover tooltip, clean y-ticks. */
export function DailyChart({ days }: { days: { date: string; cost: number }[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(...days.map((d) => d.cost), 0);
  const top = niceCeil(max);
  const ticks = [0, top / 2, top];
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });

  return (
    <div className="relative">
      <div className="flex gap-2">
        {/* y-axis */}
        <div className="relative h-44 w-12 shrink-0 text-right text-[11px] text-muted-foreground tabular-nums">
          {ticks.map((t) => (
            <span key={t} className="absolute right-0 translate-y-1/2" style={{ bottom: `${(t / top) * 100}%` }}>
              {usd(t, top < 0.1 ? 3 : top < 1 ? 2 : 0)}
            </span>
          ))}
        </div>
        <div className="relative h-44 flex-1">
          {/* hairline grid */}
          {ticks.map((t) => (
            <div key={t} className="absolute inset-x-0 border-t border-border" style={{ bottom: `${(t / top) * 100}%` }} />
          ))}
          <div className="absolute inset-0 flex items-end gap-[2px]" onMouseLeave={() => setHover(null)}>
            {days.map((d, i) => {
              const h = top > 0 ? (d.cost / top) * 100 : 0;
              return (
                <div
                  key={d.date}
                  className="flex h-full flex-1 cursor-default items-end justify-center"
                  onMouseEnter={() => setHover(i)}
                  aria-label={`${d.date}: ${usd(d.cost, 4)}`}
                  role="img"
                >
                  <div
                    className="w-full max-w-6 rounded-t-[4px] transition-opacity"
                    style={{
                      height: d.cost > 0 ? `max(${h}%, 2px)` : 0,
                      background: "var(--chart-series)",
                      opacity: hover === null || hover === i ? 1 : 0.45,
                    }}
                  />
                </div>
              );
            })}
          </div>
          {hover !== null && days[hover] && (
            <div
              className="pointer-events-none absolute -top-2 z-10 -translate-x-1/2 -translate-y-full rounded-lg border bg-popover px-2.5 py-1.5 text-xs shadow-md"
              style={{ left: `${((hover + 0.5) / days.length) * 100}%` }}
            >
              <p className="text-muted-foreground">{formatDay(days[hover].date)}</p>
              <p className="font-medium tabular-nums">{usd(days[hover].cost, 4)}</p>
            </div>
          )}
        </div>
      </div>
      {/* x-axis: first, middle, last day + today marker */}
      <div className="mt-1 flex justify-between pl-14 text-[11px] text-muted-foreground">
        <span>{formatDay(days[0]?.date)}</span>
        {days.some((d) => d.date === today) && <span>Today: {usd(days.find((d) => d.date === today)!.cost, 2)}</span>}
        <span>{formatDay(days[days.length - 1]?.date)}</span>
      </div>
    </div>
  );
}

function niceCeil(v: number): number {
  if (v <= 0) return 1;
  const exp = Math.pow(10, Math.floor(Math.log10(v)));
  const n = v / exp;
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
  return step * exp;
}

function formatDay(date?: string): string {
  if (!date) return "";
  return new Date(`${date}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}
