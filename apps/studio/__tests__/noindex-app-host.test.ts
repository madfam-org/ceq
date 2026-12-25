// @vitest-environment node
/**
 * app.ceq.lol stays out of search engines; ceq.lol stays in.
 *
 * One process serves both hosts, so a mistake in either direction is silent: the
 * studio's sign-in page stays listed, or the public site quietly drops out of
 * search. Both directions are asserted everywhere below.
 *
 * The header is set in `server-entry.mjs`, on the Node response. The deployed
 * file is run here as it is, in its own process, in front of a small stand-in
 * for the `server.js` that only exists after a build. What Next itself answers
 * is checked over HTTP by `scripts/studio-standalone-header-smoke.sh`.
 */
import { spawn, type ChildProcess } from "node:child_process";
import { copyFileSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import { NextRequest } from "next/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { config, isAppHost, middleware } from "../src/middleware";
import {
  ACCESS_TOKEN_COOKIE,
  REFRESH_TOKEN_COOKIE,
} from "@/lib/session-cookies";

const STUDIO = path.resolve(__dirname, "..");
const NOINDEX = "noindex, nofollow";

// The estate's ruling R40: closed on app hosts, open on public sites.
const AI_CRAWLERS = [
  "ClaudeBot",
  "anthropic-ai",
  "GPTBot",
  "OAI-SearchBot",
  "ChatGPT-User",
  "PerplexityBot",
  "Google-Extended",
  "CCBot",
  "Applebot-Extended",
];

/** Answers in each of the ways a Node server can send its headers. */
const STAND_IN_SERVER = `
import http from "node:http";
http.createServer((req, res) => {
  switch (req.url) {
    case "/redirect":
      res.writeHead(307, { Location: "/login?returnTo=%2F" });
      return res.end();
    case "/slash/":
      res.statusCode = 308;
      res.setHeader("Location", "/slash");
      return res.end("/slash");
    case "/json":
      res.writeHead(401, "Unauthorized", { "content-type": "application/json" });
      return res.end("{}");
    case "/static":
      res.setHeader("cache-control", "public, max-age=31536000, immutable");
      res.write("chunk");
      return res.end();
    case "/upstream":
      res.setHeader("x-robots-tag", "all");
      return res.end("proxied");
    case "/missing":
      res.statusCode = 404;
      return res.end();
    default:
      res.setHeader("content-type", "text/html");
      return res.end("page");
  }
}).listen(0, "127.0.0.1", function () {
  console.log("listening " + this.address().port);
});
`;

let dir: string;
let child: ChildProcess;
let port: number;

beforeAll(async () => {
  dir = mkdtempSync(path.join(tmpdir(), "ceq-noindex-"));
  copyFileSync(
    path.join(STUDIO, "server-entry.mjs"),
    path.join(dir, "server-entry.mjs"),
  );
  // `.js` is what the entry imports; this makes it a module in the temp folder.
  writeFileSync(path.join(dir, "package.json"), '{"type":"module"}');
  writeFileSync(path.join(dir, "server.js"), STAND_IN_SERVER);

  child = spawn(process.execPath, [path.join(dir, "server-entry.mjs")]);
  port = await new Promise<number>((resolve, reject) => {
    let output = "";
    const read = (chunk: Buffer) => {
      output += chunk;
      const match = output.match(/listening (\d+)/);
      if (match) resolve(Number(match[1]));
    };
    child.stdout?.on("data", read);
    child.stderr?.on("data", read);
    child.on("exit", () => reject(new Error(`the entry stopped: ${output}`)));
  });
});

afterAll(() => {
  child?.kill();
  rmSync(dir, { recursive: true, force: true });
});

/** `fetch` will not send a chosen Host, so this uses node:http. */
function get(host: string, url: string) {
  return new Promise<http.IncomingMessage>((resolve, reject) => {
    http
      .get({ host: "127.0.0.1", port, path: url, headers: { host } }, (res) => {
        res.resume();
        res.on("end", () => resolve(res));
      })
      .on("error", reject);
  });
}

const RESPONSES: [string, number][] = [
  ["/", 200],
  ["/redirect", 307],
  ["/slash/", 308],
  ["/json", 401],
  ["/static", 200],
  ["/missing", 404],
];

describe("X-Robots-Tag, from the deployed entry", () => {
  it.each(RESPONSES)("is on app.ceq.lol%s (%i)", async (url, status) => {
    const res = await get("app.ceq.lol", url);
    expect(res.statusCode).toBe(status);
    expect(res.headers["x-robots-tag"]).toBe(NOINDEX);
  });

  it.each(RESPONSES)("is not on ceq.lol%s (%i)", async (url, status) => {
    const res = await get("ceq.lol", url);
    expect(res.statusCode).toBe(status);
    expect(res.headers).not.toHaveProperty("x-robots-tag");
  });

  it("leaves the other headers of a response alone", async () => {
    const redirect = await get("app.ceq.lol", "/redirect");
    expect(redirect.headers.location).toBe("/login?returnTo=%2F");
    const json = await get("app.ceq.lol", "/json");
    expect(json.headers["content-type"]).toBe("application/json");
  });

  it("wins over a value a proxied answer brought", async () => {
    const res = await get("app.ceq.lol", "/upstream");
    expect(res.headers["x-robots-tag"]).toBe(NOINDEX);
  });

  it.each([
    "app.ceq.lol",
    "app.ceq.lol:443",
    "app.preview.ceq.lol",
    "ceq.lol",
    "www.ceq.lol",
    "notapp.ceq.lol",
    "example.com",
  ])("agrees with the middleware about which site %s is", async (host) => {
    const res = await get(host, "/");
    expect(res.headers["x-robots-tag"] === NOINDEX).toBe(isAppHost(host));
  });
});

function visit(url: string, headers: Record<string, string> = {}) {
  return middleware(
    new NextRequest(url, { headers: { host: new URL(url).host, ...headers } }),
  );
}

/** Group name to rules, reading a robots file the way a crawler does. */
function robotsGroups(text: string): Map<string, string[]> {
  const groups = new Map<string, string[]>();
  let names: string[] = [];
  let inRules = false;
  for (const raw of text.split("\n")) {
    const line = raw.replace(/#.*/, "").trim();
    if (!line) continue;
    const agent = line.match(/^User-agent:\s*(.+)$/i)?.[1];
    if (agent) {
      if (inRules) names = [];
      inRules = false;
      names.push(agent);
      groups.set(agent, groups.get(agent) ?? []);
    } else {
      inRules = true;
      for (const name of names) groups.get(name)?.push(line);
    }
  }
  return groups;
}

describe("/robots.txt", () => {
  it("reaches the middleware, which knows the host", () => {
    const matches = config.matcher.some((source) =>
      new RegExp(`^${source}$`).test("/robots.txt"),
    );
    expect(matches).toBe(true);
  });

  it("answers 200 text on app.ceq.lol, without a session", () => {
    const res = visit("https://app.ceq.lol/robots.txt");
    expect(res.status).toBe(200);
    expect(res.headers.get("location")).toBeNull();
    expect(res.headers.get("content-type")).toBe("text/plain; charset=utf-8");
  });

  it("answers the same to a signed-in visitor", async () => {
    const res = visit("https://app.ceq.lol/robots.txt", {
      cookie: `${ACCESS_TOKEN_COOKIE}=a; ${REFRESH_TOKEN_COOKIE}=b`,
    });
    expect(await res.text()).toBe(
      await visit("https://app.ceq.lol/robots.txt").text(),
    );
  });

  it("closes app.ceq.lol to the AI crawlers and to nobody else", async () => {
    const groups = robotsGroups(
      await visit("https://app.ceq.lol/robots.txt").text(),
    );
    // Open on purpose: a crawler that may not fetch a page cannot read the
    // noindex header on it.
    expect(groups.get("*")).toEqual(["Allow: /"]);
    expect([...groups.keys()].sort()).toEqual(["*", ...AI_CRAWLERS].sort());
    for (const name of AI_CRAWLERS) {
      expect(groups.get(name)).toEqual(["Disallow: /"]);
    }
  });

  it("is left to Next's 404, and so to Cloudflare, on ceq.lol", async () => {
    const res = visit("https://ceq.lol/robots.txt");
    expect(res.headers.get("x-middleware-next")).toBe("1");
    expect(res.headers.get("location")).toBeNull();
    expect(await res.text()).toBe("");
  });
});
