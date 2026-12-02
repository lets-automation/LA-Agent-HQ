"use client";

import { useEffect } from "react";

/** Browser tab title for client-rendered pages: "Agents · LA Agent HQ" (empty = just the app name). */
export function usePageTitle(title: string | null | undefined) {
  useEffect(() => {
    document.title = title ? `${title} · LA Agent HQ` : "LA Agent HQ";
  }, [title]);
}
