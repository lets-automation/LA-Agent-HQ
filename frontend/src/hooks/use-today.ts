"use client";

import useSWR from "swr";
import type { TodayData } from "@/lib/types";

/** The Today home page data (also gives the Agents page each agent's live state). */
export function useToday() {
  return useSWR<TodayData>("/api/today", { refreshInterval: 15_000 });
}
