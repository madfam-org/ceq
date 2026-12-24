# Client Brand-Asset DAM (`/v1/brand-kits`)

ceq is the ecosystem's designated **client-brand DAM** — the system-of-record
for a client's *source* brand book (palette, typography, logos, usage rules) and
the binary brand assets behind it. This is the storage / source-of-truth half;
ceq's existing `/v1/render` is the generation half that consumes these kits.

> This is the curated, multi-tenant layer. It is deliberately separate from the
> per-principal scratch `Asset` model (`/v1/assets`), which stores a user's own
> ML checkpoints/LoRAs keyed by `user_id`. Brand data is tenant-scoped, durable,
> and versioned — not user scratch.
>
> Ecosystem record: this designation is captured in solarpunk-foundry §IV.7
> (companion PR).

## Entities

| Table | Role |
|---|---|
| `brand_clients` (`Client`) | Tenant root. One row per Janua org, bound by `janua_org_id`. |
| `brand_kits` (`BrandKit`) | A client's brand book as **structured** source-of-truth (palette / typography / logos / guidelines) + a monotonic `version`. |
| `brand_assets` (`BrandAsset`) | A single **binary** file (logo, font, guideline PDF, photo) stored in R2, mirroring the `Asset` storage shape. |

`Client 1—* BrandKit 1—* BrandAsset`. A `BrandAsset` also denormalizes
`client_id` so the tenant fence never needs a join.

## Tenancy rule (security-critical — mirrors acervo)

**The tenant comes from the Janua token, never the URL.**

- Every tenant-scoped route resolves the caller's `Client` from the verified
  `JanuaUser.org_id` claim (`resolve_tenant`). No route names a tenant/client/org
  in its path, query, or header, so a caller authed for tenant A cannot ask for
  tenant B by URL.
- A kit/asset id belonging to another tenant returns **404, not 403** — the fence
  does not leak that another tenant's id exists.
- **No destructive verbs.** The `/v1/brand-kits` surface has **no `PUT` and no
  `DELETE`**. Updates are soft (`PATCH` bumps `version`, updates in place);
  removal is a soft-deactivate (`PATCH {"is_active": false}`), reversible. Brand
  history is append/curate-only. A route-tree test enforces this invariant against
  the live OpenAPI schema.
- Management requires an **authenticated human with a tenant**. `get_current_user`
  rejects Janua service principals (403); the router additionally requires a
  non-null `org_id`. **One exception, for tenant zero only:** the registry sync
  below.

The one place a `janua_org_id` is accepted from a request body is
`POST /v1/brand-kits/clients` (tenant onboarding) — and it is **admin-only**.

## Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/v1/brand-kits/clients` | admin | Onboard a tenant: bind a Janua org to a `Client`. |
| `GET` | `/v1/brand-kits/me/client` | tenant | The caller's resolved tenant. |
| `GET` | `/v1/brand-kits` | tenant | List the caller tenant's kits. |
| `POST` | `/v1/brand-kits` | tenant | Create/initialize a kit. |
| `GET` | `/v1/brand-kits/{id}` | tenant | Structured kit (management view). |
| `PATCH` | `/v1/brand-kits/{id}` | tenant | Soft-update structured data (bumps `version`); `is_active:false` soft-deactivates. |
| `POST` | `/v1/brand-kits/{id}/assets` | tenant | Upload a binary brand asset (multipart) → R2. |
| `GET` | `/v1/brand-kits/{id}/assets` | tenant | List a kit's binary assets. |
| `GET` | `/v1/brand-kits/{id}/assets/{assetId}` | tenant | One asset + fresh download URL. |
| `GET` | `/v1/brand-kits/{id}/tokens` | tenant | **Resolved token export — the consumer contract.** |
| `POST` | `/v1/brand-kits/sync` | machine, tenant zero | The registry writes MADFAM's own kits. Off by default. See below. |

"tenant" = an authenticated human whose token carries an org provisioned as a
`Client`.

## The exception: the registry sync of tenant zero (`POST /v1/brand-kits/sync`)

A client's brand book lives here and a person manages it. MADFAM's **own** brands
do not: their truth is MADFAM's registry (internal-devops, RFC 0110, ruling DL-1:
the brand register and the design language). ceq's kits for tenant zero are a
**copy** of it, and this route is the only thing that writes that copy, so nobody
types a kit and nobody holds a key (DL-4). Nothing here changes how a client's
kits are managed.

### Who may call it

Five things must all hold. Each is closed until a deployment opens it, so merging
this code deploys a route that answers 503.

| Check | Setting | Default |
|---|---|---|
| The switch is on | `BRAND_KIT_SYNC_ENABLED` | `false` |
| A machine token (`client_credentials`); a person is 403, an administrator too | | |
| It carries the scope | `BRAND_KIT_SYNC_SCOPE` | `ceq:brand-kit-sync` |
| Its client id is named | `BRAND_KIT_SYNC_CLIENT_IDS` (JSON list) | `[]` |
| Its organisation is tenant zero's | `BRAND_KIT_SYNC_TENANT_ORG_ID` | unset |

The scope has **one colon** on purpose. Janua reserves `ceq:<role>` so that only a
platform administrator can put it on a client; a scope with two colons
(`ceq:brand-kits:sync`) is outside that reservation.

`ceq:render`, `ceq:worker` and `ceq:produce` do not imply it and it implies none
of them. A token holding only this scope is refused on every other route: a test
walks the whole API with one and checks it gets nothing a stranger would not.
There is no development bypass.

### What it may touch

- **One tenant, from configuration.** It writes to the `Client` bound to
  `BRAND_KIT_SYNC_TENANT_ORG_ID`. The request has no field, path or query that
  names a tenant, and the token's organisation is only compared with the setting.
- **It onboards nobody.** With no `Client` row for tenant zero it answers 404,
  says so, and creates nothing. Onboarding stays `POST /v1/brand-kits/clients`.
- **Only the kits it wrote.** They carry `guidelines.sync.managed_by =
  "madfam-registry-sync"`. A kit a person made is never updated or deactivated by
  it; if one holds a name the registry wants, the whole document is a 409 and
  nothing is written.
- **Soft, like `PATCH`.** A changed kit is updated in place and its `version` goes
  up by one. A kit the document no longer lists, or now refuses, is deactivated.
  A superseded mark's asset is deactivated and its bytes are kept. No `PUT`, no
  `DELETE`: the route-tree invariant holds.
- **The same document twice changes nothing**: no `version` moves, no row is
  written, no file is uploaded. A later document with the same content moves only
  `guidelines.sync.registry.checked_commit`.
- **A hand edit of a synced kit is overwritten** by the next sync. The registry is
  the truth; change it there.

`"dry_run": true` answers what a call would do and writes nothing.

### The document

`schema: "madfam-brand-kits-sync/v1"`, then `registry` (the repository, the commit
the document was built from, and the dates of the register and the language),
`house` (the design language) and `brands` (one per brand of the register). Every
object is **closed**: a field outside the list refuses the whole document with a
422. The shape is `ceq_api.brand_kit_sync.SyncDocument`.

### What is mapped where

One kit for the house, named as the document names it, and one per brand.

| From the registry | To the kit |
|---|---|
| A house ground (`sky`, `page`, `gold`, …), day and night | `palette.<ground>` as `{light, dark}` |
| That ground's one text colour | `palette.on<Ground>` as `{light, dark}` |
| The sky, gold and page grounds; the page's text; the outline's ink | `palette.brand`, `accent`, `bg`, `ink`, `line` |
| The house's display and text faces | `typography.heading`, `typography.body`, each with its `licence` |
| The company's mark | `logos.mark`, a `logo-mark` asset |
| Squash, line, plinth; parent line; card size; contrast floors | `guidelines.geometry`, `parent_line`, `card`, `floors` |
| A brand's `ground`, `ink`, `soft`, `accent` | `palette.bg`, `ink`, `muted`, `accent` |
| A brand's one face, its weight and its web-font requests | `typography.heading` (`family`, `fallback`, `weights`, `stack`, `google_fonts`, `licence`) |
| A brand's mark, when the register has a file | `logos.primary`, a `logo-primary` asset |
| A brand's host, products, source pin and notation, and why it has no mark | `guidelines.host`, `products`, `source`, `mark` |
| The registry commit | `guidelines.sync.registry` |

Not mapped, on purpose: `palette.brand`, `brandStrong`, `accentSoft`, `surface`,
`ok`, `warn`, `danger` for a brand (the register holds four colours and names none
of these); `typography.body` and `mono` for a brand (it holds one face);
`guidelines.tagline` and `voice` (the document carries no words); the link-preview
cards.

`guidelines.sync.registry.content_commit` is the registry commit of the document
that last **changed** the kit, and `checked_commit` that of the latest document
that found it right: the first says how old the kit is, the second how recently
it was confirmed.

### What it refuses

A refused kit is not written, and one that already exists is deactivated. The
others in the same document are still written. The answer lists each with its
reasons.

| Reason | When |
|---|---|
| `brand_hold` | A product of the brand is flagged as held, or a name says «(working name)» |
| `client_owned` | A product of the brand is a client's own |
| `client_name` | The brand's key or name is another tenant's slug or name in this store |
| `typeface_licence_empty` | A typeface has no licence record: none at all, a blank id, or no address it was read at (only the id `device-stack`, a stack of the reader's own device fonts, needs no address) |
| `mark_not_ours` | The mark's text is not the file its digest names, or it does more than draw: a script, an event handler, an embedded picture or page, an entity, or a reference outside the file |

The registry's own guard refuses the first two before a document is built. They
are refused again here. ceq cannot check that a flag in the document is true, or
that a licence was really read: it checks that the record is there.

## R2 key layout (tenant-scoped, versioned)

```
brand-kits/{client_slug}/{kit_version}/{kind}/{asset_id}_{filename}
```

The client slug fences tenants apart in the object namespace; the kit version
groups a version's assets; `kind` groups by role; the `asset_id` prefix
guarantees uniqueness. Bytes go through the shared `StorageClient` (same
`ceq-assets` bucket as renders and `/v1/assets`).

## Versioning choice

A `version` integer + soft update, **not** a full per-edit history table. `PATCH`
bumps `version` and updates the structured columns in place; a consumer that must
pin records the `version` it aligned against (surfaced in the token export).
Full append-only history is a deliberate deferral — `version` is the seam a future
`brand_kit_versions` table would hang off without changing the read contract.

## The `/tokens` export contract

`GET /v1/brand-kits/{id}/tokens` returns a resolved, consumer-ready token
document — what MAP, crea-frontend, and ceq's renderer pull to **align on brand**.
It flattens the kit into named palette tokens, typography roles, and logos already
resolved to fetchable URLs, plus a pinnable `version`. No R2 knowledge is required
on the consumer side. A dangling/deactivated logo reference is skipped, not fatal.

```json
{
  "client_slug": "crea-tu-mundo",
  "kit_id": "3f2a…",
  "kit_name": "Primary",
  "version": 3,
  "palette": {
    "brand": "#7C5CFF",
    "accent": "#3CE0C0",
    "ink": {"light": "#0B0B12", "dark": "#F5F5FA"}
  },
  "typography": {
    "heading": {"family": "Space Grotesk", "weights": [500, 700]},
    "body": {"family": "Inter", "weights": [400, 600]}
  },
  "logos": {
    "primary": {
      "asset_id": "9c1e…",
      "kind": "logo-primary",
      "variant": null,
      "content_type": "image/svg+xml",
      "url": "https://…presigned…/brand-kits/crea-tu-mundo/3/logo-primary/…svg"
    }
  },
  "guidelines": {
    "clear_space": "1x cap-height on all sides",
    "min_size_px": 24,
    "tagline": "Crea tu mundo",
    "do": ["Use on dark surfaces"],
    "dont": ["Never recolor the mark"]
  },
  "generated_at": "2026-09-01T00:00:00Z"
}
```

### Contract notes for consumers

- **Address palette tokens by name** (`palette.brand`), not by position. A value is
  either a hex string or a `{light, dark}` object where the token differs by theme.
- **Typography** is keyed by role (`heading` / `body` / `mono`), each with `family`
  and `weights`; an optional `scale` may appear.
- **Logos** are keyed by logical variant (`primary`, `inverse`, `mark`, `wordmark`)
  and already resolved to a fetchable `url`. `url` is a presigned R2 URL (expires);
  fetch on use rather than storing it.
- **Pin on `version`** when an alignment must be reproducible.
