/**
 * Landing route — served at ceq.lol via middleware rewrite of `/` → `/landing`
 * for non-`app.*` hosts.
 *
 * Splitting the marketing surface onto its own route is what gives us
 * per-route cache isolation. The previous client-side `window.location.host`
 * gate inside a `"use client"` page rendered the same SSR HTML for both
 * `ceq.lol` and `app.ceq.lol`; Cloudflare cached one variant (with
 * `cache-control: s-maxage=31536000`) and served it for both hosts —
 * which is why ceq.lol started serving the studio "›Workflows / ›Queue"
 * shell instead of the marketing landing.
 *
 * The route-level split fixes that without needing `Vary: Host` (which
 * downstream CDNs/proxies handle inconsistently).
 *
 * No ecosystem banner here: it never renders inside the app, and since owner
 * ruling CS-3 (2026-12-06) not on landing pages either, until a single-offer
 * placement is ruled. See `__tests__/components/ecosystem-banner-surfaces.test.ts`.
 */
import { MarketingLanding } from "@/components/landing/marketing-landing";
import { publicPageMetadata } from "@/lib/site-metadata";

export const metadata = publicPageMetadata;

export default function LandingPage() {
  return <MarketingLanding />;
}
