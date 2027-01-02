"use client";

/**
 * Login Page
 *
 * Redirects to Janua for authentication via OIDC flow.
 */

import { useEffect, useRef, useState } from "react";
import { OpeningStudio } from "@/components/opening-studio";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/contexts/auth-context";
import { useSearchParams } from "next/navigation";
import { Terminal } from "lucide-react";
import { sanitizeReturnPath } from "@/lib/auth";

export default function LoginPage() {
  const { isAuthenticated, isApiAuthorized, isLoading, login } = useAuth();
  const searchParams = useSearchParams();
  const destination = searchParams.get("returnTo");
  const returnTo = sanitizeReturnPath(destination);
  const started = useRef(false);
  const [stalled, setStalled] = useState(false);
  // A guarded Studio route carries its local destination. A direct visit
  // to /login (including after sign-out) stays interactive.
  const fromStudio = searchParams.size === 1 && destination === returnTo;
  const pending = !stalled && isApiAuthorized !== false &&
    (isLoading || isAuthenticated || fromStudio);

  useEffect(() => {
    if (!pending) return;
    const timer = window.setTimeout(() => setStalled(true), 15_000);
    if (!isLoading && !started.current) {
      started.current = true;
      try {
        if (isAuthenticated) window.location.replace(returnTo);
        else login(returnTo, { replace: true });
      } catch {
        setStalled(true);
      }
    }
    return () => window.clearTimeout(timer);
  }, [pending, isAuthenticated, isLoading, login, returnTo]);

  if (pending) return <OpeningStudio />;

  return (
    <div className="min-h-screen flex flex-col bg-background">
      <div className="flex-1 flex flex-col items-center justify-center p-8">
        {/* Logo/Brand */}
        <div className="flex items-center gap-3">
          <Terminal className="h-10 w-10 text-primary" />
          <span className="text-3xl font-bold tracking-tight">ceq</span>
        </div>

        {/* Hero section */}
        <h1 className="mt-6 text-xl font-semibold text-foreground text-center">
          CEQ Studio — Generative Production Control Plane
        </h1>

        {/* Tagline */}
        <p className="mt-2 text-sm text-muted-foreground text-center max-w-sm">
          Reusable ComfyUI workflows, deterministic render APIs,
          cached outputs, and client-safe galleries.
          <br />
          <span className="text-xs">
            Sign in to run the Studio, queue jobs, and preserve every proof.
          </span>
        </p>

        {(stalled || isApiAuthorized === false) && (
          <p role="alert" className="mt-6 text-center text-sm text-foreground">
            Studio could not confirm your session. Please sign in again.
          </p>
        )}

        <Button
          variant="outline"
          onClick={() => login(returnTo)}
          className="mt-8 min-h-11 border-primary px-6 hover:bg-primary/15 hover:text-foreground"
        >
          Enter CEQ Studio
        </Button>
      </div>

      {/* Footer */}
      <footer className="border-t border-border px-4 py-6 text-center">
        <div className="flex flex-col items-center gap-2">
          <p className="text-xs text-muted-foreground">
            &copy; {new Date().getFullYear()} CEQ Studio. By{" "}
            <a
              href="https://madfam.io"
              className="text-muted-foreground hover:text-foreground transition-colors"
              target="_blank"
              rel="noopener noreferrer"
            >
              Innovaciones MADFAM
            </a>
            .
          </p>
          <div className="flex flex-wrap items-center justify-center gap-3 text-xs text-muted-foreground [&_a]:inline-flex [&_a]:min-h-11 [&_a]:items-center">
            <a href="https://madfam.io/privacy" className="hover:text-foreground transition-colors">Privacy Policy</a>
            <span className="hidden sm:inline" aria-hidden="true">&middot;</span>
            <a href="https://madfam.io/terms" className="hover:text-foreground transition-colors">Terms of Service</a>
            <span className="hidden sm:inline" aria-hidden="true">&middot;</span>
            <a href="https://status.madfam.io" className="hover:text-foreground transition-colors">Status</a>
          </div>
          <p className="text-xs text-muted-foreground">
            Authenticated via{" "}
            <span className="font-medium">MADFAM Identity</span>
          </p>
        </div>
      </footer>
    </div>
  );
}
