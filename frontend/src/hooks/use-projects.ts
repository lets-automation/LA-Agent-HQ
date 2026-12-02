"use client";

import useSWR from "swr";
import type { ChatProject } from "@/lib/types";

/** The current user's chat projects (folders), in their order. */
export function useProjects() {
  return useSWR<ChatProject[]>("/api/projects");
}
