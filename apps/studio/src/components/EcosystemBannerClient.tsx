'use client';

import { EcosystemBanner } from '@/vendor/ecosystem-banner';

/**
 * The MADFAM ecosystem banner, for landing pages only.
 *
 * Standing rule (2026-12-06): the banner never shows inside the app. That means
 * no signed-in studio screen and no sign-in page. Mount this from a landing
 * page file, never from a layout: `/` is the marketing landing on one host and
 * the signed-in studio on the other (see `middleware.ts`), so a pathname cannot
 * tell them apart and only the page itself knows what it is.
 *
 * `__tests__/components/ecosystem-banner-surfaces.test.ts` pins the pages that
 * mount it and fails if a layout or an app page does.
 */
export function EcosystemBannerClient() {
  return (
    <>
      {/* Room for the fixed banner, so it never covers the end of the page. */}
      <div aria-hidden="true" className="h-8" />
      <EcosystemBanner testId="ecosystem-banner" />
    </>
  );
}
