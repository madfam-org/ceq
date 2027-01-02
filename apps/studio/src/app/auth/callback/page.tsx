"use client";

import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { AlertCircle, Terminal } from "lucide-react";
import { OpeningStudio } from "@/components/opening-studio";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/contexts/auth-context";
import { getApiAudienceMismatchMessage, getSessionAuth, sanitizeReturnPath } from "@/lib/auth";

async function completeSignIn(code: string, signal: AbortSignal): Promise<string | null> {
  try {
    const response = await fetch("/api/auth/token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code }),
      signal,
    });
    if (!response.ok) return "Token exchange failed. Please sign in again.";

    const { access_token: issuedToken } = await response.json();
    const session = await getSessionAuth();
    if (!session || !issuedToken || session.accessToken !== issuedToken) {
      return "Studio could not confirm this session. Allow cookies and try again.";
    }
    if (getApiAudienceMismatchMessage(session.accessToken)) {
      return "This session cannot access Studio. Please sign in again.";
    }
    return null;
  } catch {
    return "Studio could not finish signing you in. Please try again.";
  }
}

export default function AuthCallbackPage() {
  const { login } = useAuth();
  const params = useSearchParams();
  const code = params.get("code");
  const denied = params.has("error");
  const returnTo = sanitizeReturnPath(params.get("state"));
  const [error, setError] = useState<string | null>(null);
  const exchange = useRef<{
    code: string;
    controller: AbortController;
    result: Promise<string | null>;
  } | null>(null);

  useEffect(() => {
    if (denied || !code) {
      setError("Sign-in was not completed. Please try again.");
      return;
    }

    // The code is single-use. React can set up this effect more than once.
    if (exchange.current?.code !== code) {
      const controller = new AbortController();
      exchange.current = { code, controller, result: completeSignIn(code, controller.signal) };
    }
    const { controller, result } = exchange.current;
    let active = true;
    const timer = window.setTimeout(() => {
      active = false;
      controller.abort();
      setError("Sign-in is taking longer than expected. Please try again.");
    }, 15_000);

    void result.then((message) => {
      if (!active) return;
      window.clearTimeout(timer);
      if (message) {
        setError(message);
        return;
      }

      // Reload the provider from the new session cookie and leave the
      // single-use callback out of browser history.
      try {
        window.location.replace(returnTo);
      } catch {
        setError("Studio could not open the requested page. Please try again.");
      }
    });
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [code, denied, returnTo]);

  if (!error) return <OpeningStudio />;

  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-6 bg-background p-6 text-center">
      <div className="flex items-center gap-3">
        <Terminal aria-hidden="true" className="h-10 w-10 text-primary" />
        <span className="text-3xl font-bold tracking-tight">ceq</span>
      </div>
      <div role="alert" className="max-w-sm">
        <h1 className="flex items-center justify-center gap-2 text-base font-semibold">
          <AlertCircle aria-hidden="true" className="h-5 w-5 text-destructive" />
          Authentication Error
        </h1>
        <p className="mt-2 text-sm text-muted-foreground">{error}</p>
      </div>
      {/* Retry explicitly through the provider. The login page could
          otherwise reuse an older session after a failed account change. */}
      <Button
        variant="outline"
        onClick={() => login(returnTo, { replace: true })}
        className="min-h-11 border-primary px-6 hover:bg-primary/15 hover:text-foreground"
      >
        Try Again
      </Button>
    </main>
  );
}
