// @vitest-environment node
/**
 * The link-preview picture of ceq.lol: declared on every public page, on no
 * other page, the exact approved file, and reachable without signing in.
 *
 * Each half fails silently in production. A page that loses the tags still
 * renders; a picture that is redirected to the sign-in page still "exists"; and
 * a picture declared in the root layout would show up on a link to somebody's
 * gallery, because that link answers an anonymous fetcher with the sign-in page.
 */
import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import type { Metadata } from "next";
import { NextRequest } from "next/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/font/google", () => ({
  JetBrains_Mono: () => ({ variable: "" }),
  Inter: () => ({ variable: "" }),
}));
vi.mock("@/components/providers", () => ({ Providers: () => null }));
vi.mock("@/components/ui/sonner", () => ({ Toaster: () => null }));

import { metadata as experienceMetadata } from "@/app/experience/page";
import { metadata as landingMetadata } from "@/app/landing/page";
import { metadata as rootMetadata } from "@/app/layout";
import { metadata as legalMetadata } from "@/app/legal/[slug]/page";
import { isMarketingPublicPath, middleware } from "../src/middleware";

const STUDIO = path.resolve(__dirname, "..");
const APP = path.join(STUDIO, "src", "app");

const CARD_URL = "https://ceq.lol/ceq-card-v1.png";
const CARD_ALT =
  "ceq: production control plane for generative media. A control desk and the same picture three times.";
// The approved drawing. A new drawing is a new file name AND a new hash here.
const CARD_SHA256 =
  "ba1d07ad5f90384ceb38cf8d61c5c755c4bd6ba7275752d71d7535c83052a178";

const PUBLIC_PAGES: Record<string, Metadata> = {
  "experience/page.tsx": experienceMetadata,
  "landing/page.tsx": landingMetadata,
  "legal/[slug]/page.tsx": legalMetadata,
};

/** Every page and layout under src/app, as a posix path relative to it. */
function routeFiles(dir = APP): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return routeFiles(full);
    return /^(page|layout)\.tsx$/.test(entry.name)
      ? [path.relative(APP, full).split(path.sep).join("/")]
      : [];
  });
}

function visit(url: string) {
  return middleware(
    new NextRequest(url, { headers: { host: new URL(url).host } }),
  );
}

describe("link-preview picture", () => {
  it.each(Object.entries(PUBLIC_PAGES))("%s declares it", (_file, metadata) => {
    expect(metadata.openGraph).toEqual({
      ...rootMetadata.openGraph,
      images: [
        {
          url: CARD_URL,
          width: 1200,
          height: 630,
          type: "image/png",
          alt: CARD_ALT,
        },
      ],
    });
    expect(metadata.twitter).toEqual({
      ...rootMetadata.twitter,
      card: "summary_large_image",
      images: [{ url: CARD_URL, alt: CARD_ALT }],
    });
  });

  it("covers every page the marketing host serves", () => {
    const served = routeFiles()
      .filter((file) => file.endsWith("page.tsx"))
      // `/` on ceq.lol is rewritten to /landing; app/page.tsx is the studio.
      .filter((file) => file !== "page.tsx")
      .filter((file) => isMarketingPublicPath(`/${path.posix.dirname(file)}`));
    expect(served.sort()).toEqual(Object.keys(PUBLIC_PAGES).sort());
  });

  it("is not declared by the root layout, which signed-in screens inherit", () => {
    expect(rootMetadata.openGraph).toBeDefined();
    expect(rootMetadata.openGraph).not.toHaveProperty("images");
    expect(rootMetadata.twitter).not.toHaveProperty("images");
  });

  it("is not declared by any other page or layout", () => {
    const declaring = routeFiles().filter((file) =>
      /publicPageMetadata|PREVIEW_CARD_PATH|ceq-card-v/.test(
        readFileSync(path.join(APP, file), "utf8"),
      ),
    );
    expect(declaring.sort()).toEqual(Object.keys(PUBLIC_PAGES).sort());
  });

  it("is the approved file, byte for byte", () => {
    const file = readFileSync(
      path.join(STUDIO, "public", new URL(CARD_URL).pathname),
    );
    expect(createHash("sha256").update(file).digest("hex")).toBe(CARD_SHA256);
  });

  it("is served to an anonymous request on ceq.lol", () => {
    const response = visit(CARD_URL);
    expect(response.headers.get("location")).toBeNull();
    expect(response.headers.get("x-middleware-next")).toBe("1");
  });

  it("opens that one path and nothing beside it", () => {
    for (const other of ["/ceq-card-v1.png/x", "/ceq-card-v2.png", "/gallery"]) {
      expect(visit(`https://ceq.lol${other}`).headers.get("location")).toBe(
        `https://app.ceq.lol${other}`,
      );
    }
  });
});
