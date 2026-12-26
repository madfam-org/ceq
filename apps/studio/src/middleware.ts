import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import {
  ACCESS_TOKEN_COOKIE,
  REFRESH_TOKEN_COOKIE,
} from "@/lib/session-cookies";
import { isJwtExpired } from "@/lib/jwt";
import { APP_HOST_ROBOTS_TXT } from "@/lib/app-host-robots";
import { PREVIEW_CARD_PATH } from "@/lib/site-metadata";

const APP_HOSTNAMES = new Set([
  "app.ceq.lol",
  // Local dev — accept localhost as the app surface for now since landing
  // hostname split is operator-routed (separate Cloudflare tunnel route +
  // K8s ingress).
  "localhost",
  "localhost:5801",
]);

export function isAppHost(host: string): boolean {
  return (
    APP_HOSTNAMES.has(host) ||
    host.startsWith("app.") ||
    host.startsWith("127.0.0.1")
  );
}

export function isPublicAppPath(pathname: string): boolean {
  return (
    pathname === "/login" ||
    pathname.startsWith("/login/") ||
    pathname === "/auth" ||
    pathname.startsWith("/auth/") ||
    pathname === "/legal" ||
    pathname.startsWith("/legal/") ||
    pathname === "/api/auth" ||
    pathname.startsWith("/api/auth/")
  );
}

export function isMarketingPublicPath(pathname: string): boolean {
  return (
    pathname === "/" ||
    pathname === "" ||
    // The link-preview picture. Without this a chat that fetches it is sent to
    // app.ceq.lol and from there to the sign-in page.
    pathname === PREVIEW_CARD_PATH ||
    pathname.startsWith("/landing") ||
    pathname.startsWith("/legal") ||
    pathname.startsWith("/experience")
  );
}

export function hasUsableSessionCookie(request: NextRequest): boolean {
  const accessToken = request.cookies.get(ACCESS_TOKEN_COOKIE)?.value;
  const refreshToken = request.cookies.get(REFRESH_TOKEN_COOKIE)?.value;

  if (refreshToken) return true;
  return Boolean(accessToken && !isJwtExpired(accessToken));
}

export function buildLoginRedirect(request: NextRequest): URL {
  const url = request.nextUrl.clone();
  const returnTo = `${url.pathname}${url.search}`;
  url.pathname = "/login";
  url.search = "";
  url.searchParams.set("returnTo", returnTo || "/");
  return url;
}

export function middleware(request: NextRequest) {
  const host = request.headers.get("host") ?? "";
  const { pathname, search } = request.nextUrl;

  const appHost = isAppHost(host);
  const protocol =
    request.headers.get("x-forwarded-proto") === "http" ? "http" : "https";

  // Before the sign-in gate: a crawler has no session. On ceq.lol this falls
  // through to the 404 it has always been, and Cloudflare answers that address
  // with its own managed file; serving one from here would change it.
  if (pathname === "/robots.txt") {
    return appHost
      ? new NextResponse(APP_HOST_ROBOTS_TXT, {
          headers: { "content-type": "text/plain; charset=utf-8" },
        })
      : NextResponse.next();
  }

  if (!appHost) {
    if (pathname === "/" || pathname === "") {
      const url = request.nextUrl.clone();
      url.pathname = "/landing";
      return NextResponse.rewrite(url);
    }
    if (isMarketingPublicPath(pathname)) {
      return NextResponse.next();
    }
    return NextResponse.redirect(
      `${protocol}://app.ceq.lol${pathname}${search}`,
      307,
    );
  }

  if (pathname.startsWith("/landing")) {
    return NextResponse.redirect(`${protocol}://ceq.lol/`, 307);
  }

  if (!isPublicAppPath(pathname) && !hasUsableSessionCookie(request)) {
    return NextResponse.redirect(buildLoginRedirect(request), 307);
  }

  return NextResponse.next();
}

export const config = {
  matcher: [
    "/((?!_next/static|_next/image|favicon.ico|sitemap.xml).*)",
  ],
};
