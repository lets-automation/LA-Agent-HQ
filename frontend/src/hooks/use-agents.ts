"use client";

import useSWR from "swr";
import type { Agent, ApprovalsSummary, ModelTier, ToolInfo } from "@/lib/types";

export function useAgents() {
  return useSWR<Agent[]>("/api/agents", { refreshInterval: 30_000 });
}

export function useToolCatalog() {
  return useSWR<ToolInfo[]>("/api/tools", { revalidateOnFocus: false });
}

export function useModels() {
  return useSWR<ModelTier[]>("/api/models", { revalidateOnFocus: false });
}

/** Pending approvals count for the sidebar badge (polled). */
export function useApprovalsSummary() {
  return useSWR<ApprovalsSummary>("/api/approvals/summary", { refreshInterval: 15_000 });
}
