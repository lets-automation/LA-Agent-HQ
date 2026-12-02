"use client";

import { useCallback, useMemo, useSyncExternalStore } from "react";
import { DEFAULT_QUICK, MAX_QUICK, NAV } from "@/components/shell/nav";

const KEY = "hq:quick-links";
const EVENT = "hq:quick-links-changed";

function read(): string {
  try {
    return localStorage.getItem(KEY) ?? "";
  } catch {
    return ""; // storage blocked (private mode): defaults
  }
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener("storage", onChange);
  window.addEventListener(EVENT, onChange);
  return () => {
    window.removeEventListener("storage", onChange);
    window.removeEventListener(EVENT, onChange);
  };
}

/** The person's pinned quick links (per device). Server render and first paint use the defaults (no hydration gap). */
export function useQuickLinks() {
  const raw = useSyncExternalStore(subscribe, read, () => "");
  const quick = useMemo(() => {
    try {
      const saved = raw ? (JSON.parse(raw) as string[]) : DEFAULT_QUICK;
      const known = saved.filter((href) => NAV.some((n) => n.href === href));
      return known.slice(0, MAX_QUICK);
    } catch {
      return DEFAULT_QUICK;
    }
  }, [raw]);

  const save = useCallback((next: string[]) => {
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
    } catch {
      /* storage blocked: the change lasts until reload */
    }
    window.dispatchEvent(new Event(EVENT));
  }, []);

  const pin = useCallback((href: string) => !quick.includes(href) && quick.length < MAX_QUICK && save([...quick, href]), [quick, save]);
  const unpin = useCallback((href: string) => save(quick.filter((h) => h !== href)), [quick, save]);
  return { quick, pin, unpin, full: quick.length >= MAX_QUICK };
}
