import type { Metadata } from "next";

/**
 * What a chat or a social network reads when somebody pastes a ceq link.
 *
 * Next merges metadata one top-level key at a time: a page that declares its own
 * `openGraph` replaces the layout's whole object, it does not add to it. So the
 * shared words live here once, the root layout uses them as they are, and the
 * public pages use them with the picture added.
 *
 * The picture is NOT in the root layout on purpose. Every signed-in studio
 * screen inherits that layout, and a link to somebody's gallery or template
 * answers an anonymous fetcher with the sign-in page, which inherits it too.
 * None of those may show this picture as if it were their own. See
 * `__tests__/preview-card.test.ts`.
 */

export const SITE_URL = "https://ceq.lol";

/**
 * The file is `public/ceq-card-v1.png`. Chats and social networks keep their own
 * copy by address, so a new drawing gets a new name (`-v2`), never this one.
 * `src/middleware.ts` lets this exact path through on ceq.lol.
 */
export const PREVIEW_CARD_PATH = "/ceq-card-v1.png";

const previewCard = {
  url: `${SITE_URL}${PREVIEW_CARD_PATH}`,
  width: 1200,
  height: 630,
  type: "image/png",
  alt: "ceq: production control plane for generative media. A control desk and the same picture three times.",
};

export const siteOpenGraph = {
  title: "CEQ Studio — Production Control Plane for Generative Media",
  description:
    "Run reusable templates, preserve seeds, control GPU cost, cache outputs, and ship client-ready image, audio, and 3D assets.",
  url: SITE_URL,
  siteName: "CEQ Studio by MADFAM",
  type: "website",
} satisfies Metadata["openGraph"];

export const siteTwitter = {
  card: "summary_large_image",
  title: "CEQ Studio — Production Control Plane for Generative Media",
  description:
    "Reusable ComfyUI workflows, deterministic render APIs, cached outputs, and client-safe generative production.",
} satisfies Metadata["twitter"];

/** For the pages anybody can open on ceq.lol, and for no other page. */
export const publicPageMetadata: Metadata = {
  openGraph: { ...siteOpenGraph, images: [previewCard] },
  twitter: {
    ...siteTwitter,
    images: [{ url: previewCard.url, alt: previewCard.alt }],
  },
};
