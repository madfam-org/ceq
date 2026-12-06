/**
 * Guards the standing rule on the MADFAM ecosystem banner (2026-12-06): it never
 * renders inside the app (signed-in studio screens, the sign-in page); only on
 * landing pages.
 *
 * Since owner ruling CS-3 (2026-12-06, RFC 0079) no page mounts it at all: the
 * full ticker came off the landing pages too, until a single-offer placement
 * is ruled. The pinned list below is therefore empty.
 *
 * In this app `/` is the marketing landing on one host and the signed-in studio
 * on the other, so the rule is held structurally: the banner is mounted by the
 * landing page files themselves and by nothing else.
 *
 * The guard fails when:
 *   - a page starts mounting the banner without this file's pinned list being
 *     changed too (two edits, so it cannot happen by accident);
 *   - any layout mounts it (a layout wraps app pages);
 *   - a pinned page is an app surface, or is not served on the marketing host;
 *   - the banner component is imported anywhere but the one mount component.
 */
import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { isMarketingPublicPath, isPublicAppPath } from '../../src/middleware'

const SRC = path.resolve(__dirname, '..', '..', 'src')
const APP = path.join(SRC, 'app')

function walk(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name)
    return entry.isDirectory() ? walk(full) : [full]
  })
}

const rel = (file: string) => path.relative(SRC, file).split(path.sep).join('/')
const sources = () => walk(SRC).filter((file) => /\.(tsx|ts)$/.test(file))
const read = (file: string) => readFileSync(file, 'utf8')

/** URL path of a page file. Route groups `(name)` are not part of the URL. */
function routeOf(pageFile: string): string {
  const segments = path
    .relative(APP, path.dirname(pageFile))
    .split(path.sep)
    .filter((segment) => segment && !/^\(.*\)$/.test(segment))
  return `/${segments.join('/')}`
}

// The only pages that may mount the banner: none since CS-3. Changing this list
// is a product decision (an owner-ruled single-offer placement), not a refactor.
const PINNED_BANNER_PAGES: readonly string[] = []

// Segments that mark an app surface. None may ever mount the banner.
const APP_SURFACE =
  /(^|\/)(auth|login|log-in|signin|sign-in|signup|sign-up|register|forgot-password|reset-password|onboarding|welcome|dashboard|account|settings|admin|billing|checkout|portal|queue|workflows|templates|gallery|benchmarks)(\/|$)/i

describe('ecosystem banner surfaces', () => {
  it('reads the source tree (a guard that read nothing must not pass)', () => {
    const pages = sources().filter((file) => /[\\/]page\.tsx$/.test(file))
    expect(pages.length).toBeGreaterThanOrEqual(15)
    const routes = pages.map(routeOf)
    for (const expected of ['/', '/login', '/landing', '/settings', '/queue']) {
      expect(routes).toContain(expected)
    }
  })

  it('is mounted by the pinned pages (none since CS-3) and by no other file', () => {
    const mounting = sources()
      .filter((file) => rel(file) !== 'components/EcosystemBannerClient.tsx')
      .filter((file) => /\bEcosystemBannerClient\b/.test(read(file)))
      .map(rel)
      .sort()
    expect(mounting).toEqual(PINNED_BANNER_PAGES)
  })

  it('is mounted by no layout, the root layout included', () => {
    const layouts = sources().filter((file) => /[\\/]layout\.tsx$/.test(file))
    expect(layouts.map(rel)).toContain('app/layout.tsx')
    for (const layout of layouts) {
      expect(read(layout), rel(layout)).not.toMatch(/EcosystemBanner/)
    }
  })

  it('pins only landing pages: served on the marketing host, never an app surface', () => {
    for (const page of PINNED_BANNER_PAGES) {
      const route = routeOf(path.join(SRC, page))
      expect(route, page).not.toMatch(APP_SURFACE)
      expect(isMarketingPublicPath(route), route).toBe(true)
      // A page the app host serves without a session is a sign-in or legal page.
      expect(isPublicAppPath(route), route).toBe(false)
    }
  })

  it('has one mount component, and nothing else imports the banner', () => {
    const importers = sources()
      .filter((file) => !file.includes(`${path.sep}vendor${path.sep}`))
      .filter((file) => /from ['"]@\/vendor\/ecosystem-banner['"]/.test(read(file)))
      .map(rel)
    expect(importers).toEqual(['components/EcosystemBannerClient.tsx'])
    expect(read(path.join(SRC, 'components', 'EcosystemBannerClient.tsx'))).not.toMatch(
      /forceVisible/,
    )
  })
})
