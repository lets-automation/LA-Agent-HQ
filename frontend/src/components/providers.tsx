"use client";

import { useMemo } from "react";
import { useRouter } from "next/navigation";
import { ThemeProvider } from "next-themes";
import { SWRConfig, type SWRConfiguration } from "swr";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ApiError, fetcher } from "@/lib/api";

export function Providers({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const swr = useMemo<SWRConfiguration>(
    () => ({
      fetcher,
      revalidateOnFocus: true,
      // A brief network or server hiccup retries a few times; a real "no" (401/403/404/422) doesn't.
      onErrorRetry: (error, _key, _config, revalidate, { retryCount }) => {
        if (error instanceof ApiError && error.status < 500) return;
        if (retryCount >= 3) return;
        setTimeout(() => void revalidate({ retryCount }), 2000 * 2 ** retryCount);
      },
      // The session ran out (or was signed out elsewhere): back to the login page instead of empty screens.
      onError: (error) => {
        if (error instanceof ApiError && error.status === 401 && !window.location.pathname.startsWith("/login")) router.replace("/login");
      },
    }),
    [router],
  );
  return (
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
      <SWRConfig value={swr}>
        <TooltipProvider>
          {children}
          <Toaster richColors position="top-center" />
        </TooltipProvider>
      </SWRConfig>
    </ThemeProvider>
  );
}
