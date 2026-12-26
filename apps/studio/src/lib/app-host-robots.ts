/**
 * AI crawlers the estate's ruling R40 keeps off app, admin and API hosts. The
 * same ruling allows them on public sites, so this list is not for ceq.lol.
 */
export const BLOCKED_AI_CRAWLERS = [
  "ClaudeBot",
  "anthropic-ai",
  "GPTBot",
  "OAI-SearchBot",
  "ChatGPT-User",
  "PerplexityBot",
  "Google-Extended",
  "CCBot",
  "Applebot-Extended",
] as const;

/**
 * `/robots.txt` of app.ceq.lol, served by `src/middleware.ts`.
 *
 * `User-agent: *` stays open on purpose. What takes this host out of search
 * results is the `X-Robots-Tag: noindex, nofollow` that `server-entry.mjs` puts
 * on every response, and a crawler only sees it if it may fetch the page.
 * Closing the file would hide that header and leave the bare address listed.
 *
 * Cloudflare puts its own managed block in front of this text.
 */
export const APP_HOST_ROBOTS_TXT = `# app.ceq.lol is the ceq studio, behind sign-in. It is not for search results.
#
# "User-agent: *" is open on purpose. Every response here carries
# "X-Robots-Tag: noindex, nofollow", and a search crawler has to fetch a page to
# read it. A closed file would keep the bare address listed.
User-agent: *
Allow: /

# AI crawlers do not read application hosts. They may read https://ceq.lol.
${BLOCKED_AI_CRAWLERS.map((name) => `User-agent: ${name}`).join("\n")}
Disallow: /
`;
