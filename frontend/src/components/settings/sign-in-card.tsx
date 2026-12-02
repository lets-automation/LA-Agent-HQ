"use client";

import { useEffect, useState } from "react";
import { CheckCircle2, Copy, ExternalLink, Loader2, Lock, LogIn, LogOut } from "lucide-react";
import { toast } from "sonner";
import { ConfirmButton } from "@/components/confirm-button";
import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";
import type { McpServerDetail } from "@/lib/types";

const RETURN_MESSAGES: Record<string, [kind: "success" | "error" | "info", text: string]> = {
  ok: ["success", "Signed in. Agents can use this app now."],
  cancelled: ["info", "Sign-in was cancelled. Nothing changed."],
  failed: ["error", "Sign-in didn't finish. Press Sign in to try again."],
};

/** "Sign in with Google" (or another provider) for a connected app, with the one-time setup when it's missing. */
export function SignInCard({ app, onChanged }: { app: McpServerDetail; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const oauth = app.oauth;

  // Coming back from the provider: say what happened, then tidy the address bar.
  useEffect(() => {
    const result = new URLSearchParams(window.location.search).get("signin");
    if (result && RETURN_MESSAGES[result]) {
      const [kind, text] = RETURN_MESSAGES[result];
      toast[kind](text);
      window.history.replaceState(null, "", window.location.pathname);
    }
  }, []);

  if (!oauth) return null;
  const provider = oauth.provider;

  async function signIn() {
    setBusy(true);
    try {
      const { url } = await api<{ url: string }>(`/api/mcp/${app.id}/signin`, { method: "POST" });
      window.location.assign(url); // the provider's consent screen; it sends you back here
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't start sign-in.");
      setBusy(false);
    }
  }

  if (app.signin === "signed_in") {
    return (
      <section className="flex flex-wrap items-center gap-3 rounded-2xl border p-4 text-sm" style={{ borderColor: "color-mix(in oklab, var(--status-good) 40%, transparent)" }}>
        <CheckCircle2 className="size-5 shrink-0" style={{ color: "var(--status-good)" }} aria-hidden />
        <span className="min-w-0 flex-1">
          <span className="block font-medium">Signed in to {provider}</span>
          <span className="block text-muted-foreground">{oauth.account ? `as ${oauth.account} · ` : ""}agents use this account, and it renews by itself.</span>
        </span>
        <ConfirmButton
          variant="outline"
          size="sm"
          title={`Sign out of ${provider}?`}
          description={`Agents can't use ${app.label} until you sign in again.`}
          confirmLabel="Sign out"
          onConfirm={() => api(`/api/mcp/${app.id}/signin`, { method: "DELETE" }).then(onChanged)}
        >
          <LogOut /> Sign out
        </ConfirmButton>
      </section>
    );
  }

  if (app.signin !== "required") return null;
  return (
    <section className="rounded-2xl border p-4 text-sm" style={{ borderColor: "color-mix(in oklab, var(--status-warning) 45%, transparent)", background: "color-mix(in oklab, var(--status-warning) 6%, transparent)" }}>
      <div className="flex flex-wrap items-center gap-3">
        <Lock className="size-5 shrink-0" style={{ color: "var(--status-warning)" }} aria-hidden />
        <span className="min-w-0 flex-1">
          <span className="block font-medium">Sign in to {provider} to use {app.label}</span>
          <span className="block text-muted-foreground">Agents can see its tools, but every action is refused until you sign in.</span>
        </span>
        <Button disabled={!oauth.ready || busy} onClick={() => void signIn()}>
          {busy ? <Loader2 className="animate-spin" /> : <LogIn />} Sign in with {provider}
        </Button>
      </div>
      {!oauth.ready && (
        <details className="mt-3 rounded-xl bg-background/70 p-3" open>
          <summary className="cursor-pointer font-medium select-none">One-time setup ({provider === "Google" ? "about 5 minutes" : "needed once"})</summary>
          {provider === "Google" ? (
            <ol className="mt-2 list-decimal space-y-1.5 pl-5 text-muted-foreground">
              <li>
                Open{" "}
                <a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 text-foreground underline">
                  Google Cloud → Credentials <ExternalLink className="size-3" />
                </a>{" "}
                (any project of yours).
              </li>
              <li>Set up the consent screen: your app name, and add your own Google account as a test user.</li>
              <li>
                Create an <b>OAuth client ID</b> of type <b>Web application</b>, with this authorized redirect URI:
                <span className="mt-1 flex items-center gap-1">
                  <code className="min-w-0 flex-1 truncate rounded bg-muted px-1.5 py-0.5 text-xs text-foreground">{oauth.redirect_uri}</code>
                  <Button size="icon-sm" variant="ghost" aria-label="Copy redirect URI" onClick={() => void navigator.clipboard.writeText(oauth.redirect_uri).then(() => toast.success("Copied"))}>
                    <Copy />
                  </Button>
                </span>
              </li>
              <li>Enable the API for this app in the same project (for Gmail: the Gmail API).</li>
              <li>
                Put the client ID and secret in <code className="rounded bg-muted px-1">.env</code> as <code className="rounded bg-muted px-1">GOOGLE_OAUTH_CLIENT_ID</code> and{" "}
                <code className="rounded bg-muted px-1">GOOGLE_OAUTH_CLIENT_SECRET</code>, then restart: <code className="rounded bg-muted px-1">docker compose up -d api worker</code>.
              </li>
            </ol>
          ) : (
            <p className="mt-2 text-muted-foreground">{oauth.why}</p>
          )}
        </details>
      )}
    </section>
  );
}
