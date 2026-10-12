"use client";

import useSWR from "swr";
import type { Conversation } from "@/lib/types";

/** The current user's chats, newest first (shared cache for sidebar + chat view). */
export function useChats() {
  return useSWR<Conversation[]>("/api/conversations");
}
