# CEQ API

FastAPI backend for Creative Entropy Quantized — ComfyUI workflow orchestration and job management.

## Overview

The CEQ API handles:
- Workflow CRUD and versioning
- Job queue management (Redis)
- Asset indexing and search
- Output management and publishing
- Integration with GPU workers via Vast.ai/Furnace

**Port:** 5800
**Domain:** api.ceq.lol

## Quick Start

```bash
# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -e .

# Configure environment
cp .env.example .env
# Edit .env with your settings

# Run database migrations
alembic upgrade head

# Run development server
uvicorn ceq_api.main:app --port 5800 --reload
```

## API Endpoints

### Workflows

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/v1/workflows` | Create workflow |
| `GET` | `/v1/workflows` | List workflows |
| `GET` | `/v1/workflows/{id}` | Get workflow |
| `PUT` | `/v1/workflows/{id}` | Update workflow |
| `DELETE` | `/v1/workflows/{id}` | Delete workflow |
| `POST` | `/v1/workflows/{id}/run` | Execute workflow |

### Jobs

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/v1/jobs` | List jobs |
| `GET` | `/v1/jobs/{id}` | Get job status |
| `DELETE` | `/v1/jobs/{id}` | Cancel job |
| `WS` | `/v1/jobs/{id}/stream` | Real-time updates |

### Templates

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/v1/templates` | List templates |
| `GET` | `/v1/templates/{id}` | Get template |
| `POST` | `/v1/templates/{id}/fork` | Fork to workflow |
| `POST` | `/v1/templates/{id}/run` | Run template directly |

Templates tagged `pro` or `premium` require a paid Janua role (`pro`,
`premium`, `studio`, or CEQ/plan/tier-prefixed variants) or `admin` before
`fork`/`run`. Workflows derived from premium templates enforce the same check
on `/v1/workflows/{id}/run`, so fork-then-run cannot bypass the gate.

### Assets

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/v1/assets` | List assets |
| `POST` | `/v1/assets` | Upload asset |
| `GET` | `/v1/assets/{id}` | Get asset |

`/v1/assets` is per-principal **scratch** (a user's own ML checkpoints/LoRAs,
keyed by `user_id`). For a client's curated, multi-tenant **brand book**, see the
Brand-kit DAM below — a separate, tenant-scoped, durable surface.

### Brand-kit DAM (`/v1/brand-kits`)

ceq is the ecosystem's designated **client-brand DAM** — the system-of-record for
a client's source brand book (palette, typography, logos, usage rules) and the
binary brand assets behind it. Tenant is derived from the Janua token (never the
URL); the surface has **no destructive verbs** (append / soft-update only).

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `POST` | `/v1/brand-kits/clients` | admin | Onboard a tenant (bind a Janua org to a Client) |
| `GET` | `/v1/brand-kits/me/client` | tenant | The caller's resolved tenant |
| `GET` | `/v1/brand-kits` | tenant | List the caller tenant's kits |
| `POST` | `/v1/brand-kits` | tenant | Create/initialize a kit |
| `GET` | `/v1/brand-kits/{id}` | tenant | Structured kit (palette/type/logos/guidelines) |
| `PATCH` | `/v1/brand-kits/{id}` | tenant | Soft-update (bumps `version`); `is_active:false` soft-deactivates |
| `POST` | `/v1/brand-kits/{id}/assets` | tenant | Upload a binary brand asset (multipart) → R2 |
| `GET` | `/v1/brand-kits/{id}/assets` | tenant | List a kit's binary assets |
| `GET` | `/v1/brand-kits/{id}/assets/{assetId}` | tenant | One asset + presigned download URL |
| `GET` | `/v1/brand-kits/{id}/tokens` | tenant | **Resolved token export — the consumer contract** |
| `POST` | `/v1/brand-kits/sync` | machine, tenant zero | The registry writes MADFAM's own kits (scope `ceq:brand-kit-sync`, off by default) |

The `/tokens` export is what MAP, crea-frontend, and ceq's renderer pull to align
on brand. Full model, tenancy rule, R2 layout, and token-export contract:
[`docs/BRAND_DAM.md`](docs/BRAND_DAM.md).

### Outputs

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/v1/outputs` | List outputs |
| `GET` | `/v1/outputs/{id}` | Get output |
| `POST` | `/v1/outputs/{id}/publish` | Publish to channel |

### Credits

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/v1/credits/balance` | user | Current authenticated user's credit balance |
| `GET` | `/v1/credits/ledger` | user | Paginated authenticated user's credit ledger |
| `POST` | `/v1/credits/grants` | admin | Idempotently grant credits to a Janua user |

Credit ledger entries are append-only integer amounts. Positive values grant or
refund credits; negative values consume credits. Every entry carries an
`idempotency_key` so retries cannot double-grant or double-charge.

Render-path credit debits are implemented behind
`RENDER_CREDIT_DEBITS_ENABLED=false` by default. When enabled, `/v1/render/*`
cache misses require enough balance and append exactly one debit keyed by user,
template, and render hash after a successful R2 cache write. Cache hits do not
debit credits.

### Render (generative assets)

Deterministic, cached renders — same input returns the same URL (R2 cache).
Use these endpoints when a consumer needs an asset URL to cache on its own
records (e.g. card thumbnails on Rondelio card records).

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/v1/render/card` | Render card-standard thumbnail (512×768 PNG) |
| `POST` | `/v1/render/thumbnail` | Generic render; caller supplies template name |
| `POST` | `/v1/render/audio` | Render audio asset (`audio/wav`). Default template: `tone-beep` — parametric sine + ADSR envelope |
| `POST` | `/v1/render/3d` | Render 3D asset (`model/gltf-binary`). Default template: `card-plate` — parametric rounded-rectangle plate |
| `GET` | `/v1/render/templates` | List available templates + versions |
| `POST` | `/v1/render/link-preview-card` | Render a link-preview card (1200×630 PNG) **and keep its record** — see below |
| `GET` | `/v1/render/link-preview-cards` | List the caller's tenant's cards on record and which are current |

Request shape:
```json
{"template": "card-standard", "data": {"title": "...", "accent": "#...", ...}}
```

Response shape (same for cache hit + miss):
```json
{
  "url": "https://cdn.../render/card-standard/<hash>.png",
  "storage_uri": "r2://ceq-assets/render/card-standard/<hash>.png",
  "hash": "<sha256>",
  "template": "card-standard",
  "template_version": "1",
  "content_type": "image/png",
  "cached": true
}
```

Clients should prefer the `@ceq/sdk` package (`packages/sdk`) over raw HTTP.

#### Built-in deterministic templates

| Template | Family | Output | Notes |
|---|---|---|---|
| `card-standard` | image | 512×768 PNG | Game-facing card face: title, subtitle, glyph, rarity badge |
| `hyperobject-card` | image | 512×768 PNG | Cross-surface hyperobject portrait — see below |
| `tone-beep` | audio | 16-bit PCM WAV | Parametric sine + ADSR envelope |
| `card-plate` | 3D | GLB (glTF 2.0) | Parametric rounded-rectangle plate |
| `link-preview-card` | image | 1200×630 PNG | A brand's link-preview (Open Graph) card — see below |

Reach `hyperobject-card` through `POST /v1/render/thumbnail` with an explicit
`template` (the `/card` endpoint defaults to `card-standard`).

#### `hyperobject-card`

A portrait for an entity that exists across several ecosystem surfaces at once
— a yantra4d commons cartridge, a fashion-cabinet rank, a Selva species. Where
`card-standard` renders one game-facing face, this template carries
cross-surface identity: classification, palette, vector silhouette, provenance,
and per-locale names.

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes | Primary name; ellipsized to fit beside the tier pill |
| `domain_or_family` | string | yes | Classification line, letterspaced small caps |
| `secondary_name` | string | no | Sub-title under the accent rule |
| `tier_or_rarity` | string | no | Short tag rendered as a top-right pill |
| `accent` | hex string | no | Default `#7C5CFF`; drives gradient, rule, pill, glyph |
| `palette` | hex string[] | no | Up to 3 chips; extra entries dropped, not rejected |
| `silhouette` | `[[x, y], ...]` | no | Normalized 0..1 polyline, drawn as the hero glyph |
| `description` | string | no | Wrapped, max 3 lines |
| `provenance_line` | string | no | e.g. `yantra4d commons · CERN-OHL-W` |
| `locale_lines` | `[{lang, text}]` | no | Small per-locale name lines |

Silhouette handling — a hyperobject without a vector form is still legitimate,
so degenerate geometry falls back to a monogram rather than erroring:

- absent, empty, or fewer than 3 *distinct* points → monogram fallback (first
  character of `name`)
- more than 200 points → decimated with a fixed stride (deterministic)
- coordinates outside 0..1 → clamped, since exporters emit small out-of-range
  values from float rounding
- non-`[x, y]` entries or non-numeric coordinates → `ValueError` → HTTP 422

Example:

```json
{
  "template": "hyperobject-card",
  "data": {
    "name": "Hyperobject 100",
    "secondary_name": "Cartridge · sandbox",
    "domain_or_family": "yantra4d commons",
    "tier_or_rarity": "T1",
    "accent": "#7C5CFF",
    "palette": ["#7C5CFF", "#3CE0C0", "#FFB03C"],
    "silhouette": [[0.5, 0.05], [0.95, 0.5], [0.5, 0.95], [0.05, 0.5]],
    "description": "A form that exists across surfaces at once.",
    "provenance_line": "yantra4d commons · CERN-OHL-W",
    "locale_lines": [{"lang": "es", "text": "Hiperobjeto 100"}]
  }
}
```

Batch callers (bulk portrait generation over a catalogue) should authenticate
with a Janua `client_credentials` service principal rather than a user session
— see [`docs/SERVICE_CREDENTIALS.md`](../../docs/SERVICE_CREDENTIALS.md).
`/v1/render/thumbnail` is on the service-reachable surface.

#### `link-preview-card`

The picture an application draws when one of a brand's links is pasted: the line
that says what the product is, its name in its own typeface and accent colour, a
foot rail with the address and the parent line on a white sign, and the product's
isometric scene on a hexagonal plinth (the company's own card carries its mark
instead). The look is MADFAM's, ruled in `internal-devops`
(`docs/brand/preview-cards.md`, RFC 0110 ruling DL-5); that repository's manifest
stays the input, and this template draws the card the owner chose there.

**How it draws (no browser, no network).** The card is composed as one SVG
document and rasterised by [resvg](https://github.com/linebender/resvg) through
the `resvg-py` wheel. Text is shaped by HarfBuzz (`uharfbuzz`) and written as
glyph outlines from typefaces bundled in `src/ceq_api/render/assets/fonts/`, so
nothing is fetched while rendering and the output is the same bytes on every
machine. Both wheels are self-contained (no system package), and both are pinned
exactly in `pyproject.toml`.

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes | The product's display name |
| `host` | string | yes | Its address, as a host name |
| `lang` | string | yes | Language tag of the line (`es`, `en`, `pt`) |
| `line` | string | yes | One sentence, at most 68 characters, carrying no count or price |
| `colours` | `{ground, ink, soft, accent}` | yes | Six-digit hex each |
| `typeface` | `{face, weight}` | yes | `face` is a CSS `font-family` list; `weight` defaults to 700 |
| `scene` | `{name, colours}` | product card | One of the scenes in `render/vendor/preview_card_scenes.py`, with exactly the colours that scene reads |
| `mark_svg` | string (SVG) | where the scene holds a mark, and on the company card | The brand's own mark |
| `parent` | `{line, name, mark_svg}` | product card | «Hecho por» · the parent's name · the parent's mark |
| `entity` | `{name, place}` | company card | The entity line, in place of the parent line |

The list is **closed**: any other field is refused. The data carries the brand
kit's values; the template reads no kit row and depends on none existing.

Refusals (HTTP 422, with the reason):

- data outside the closed list of fields, at any level;
- a `line` that carries a number (`24 teams`, `$9`; a word such as `3D` is not a
  count), is longer than 68 characters, or does not fit three rows;
- a mark that is not a self-contained SVG drawing: not XML, a root that is not
  `<svg>`, a `<script>`, `<image>`, `<style>`, `<foreignObject>` or link, an
  `href` or `url()` that points outside the file, an entity declaration;
- a `scene.name` the template does not know, or a scene colour missing or not
  that scene's;
- colours under the contrast floors of MADFAM's design language: 4.5:1 for `ink`
  and `soft` on the ground, 3:1 for `accent`;
- a typeface that is not bundled (below).

**Typefaces.** A typeface is bundled only once its licence has been read
(RFC 0110, DL-7). `assets/fonts/FONTS.json` records, for every file, where it
came from, what was done to it, the licence, where the licence was read and on
which day, and its SHA-256; a test holds the files to it.
`scripts/vendor-link-preview-fonts.py` makes them: each is the official variable
font pinned at the one weight a card uses, so its outlines are whole numbers and
no interpolation is left to round differently on another machine. A
`font-family` list resolves to its first bundled name, then to the nearest
bundled weight by CSS's own rule. Three generic names stand in for system faces
whose licence does not allow bundling: `serif` (Gelasio, for Georgia),
`monospace` (DejaVu Sans Mono, for SF Mono and Menlo) and `sans-serif` (Inter,
for the system interface face). To add a typeface or a weight: read its licence,
add a row to the script, run it, add the family to `render/typeset.py`.

**Scenes.** `render/vendor/preview_card_scenes.py` is a byte-for-byte copy of
`internal-devops` `scripts/preview_card_scenes.py`. `render/vendor/VENDORED.json`
holds its checksum, `internal-devops` holds the same checksum beside its
manifest, and a test on each side fails when its file moves. Never edit the copy
here: change the scene there, copy the file, set both checksums and bump the
template's version.

**The record.** `/v1/render/thumbnail` renders this template like any other and
keeps nothing. `POST /v1/render/link-preview-card` also keeps a record, in R2
beside the object (no table, no migration):

```
render-records/{tenant}/link-preview-card/{subject}/{hash}.json    one per render, written once
render-records/{tenant}/link-preview-card/{subject}/current.json   which hash is that subject's render now
```

`{tenant}` is the caller's organization, taken from the token and never from the
request. `{subject}` is the caller's slug for the card. The record holds the
input itself, its SHA-256, the template and its version, the object's address,
SHA-256 and size, the bundled typeface files the type was set with, the `source`
the caller gave (a repository, a path and a commit), when it was rendered and by
which principal.

```json
{"subject": "nauta", "data": { ... }, "source": "madfam-org/internal-devops@<commit> ecosystem/brand/preview-cards.yaml"}
```

`GET /v1/render/link-preview-cards` lists the tenant's subjects: the hash and
address of each one's current render, `up_to_date` (whether that render was made
by the template version registered now — a bump leaves the record in place and
turns this false until the card is asked for again), and `superseded`, the
hashes of its earlier renders. It reads one small object per subject, which is
right for tens or hundreds of cards; a tenant with many thousands needs a table.

`tests/test_link_preview_card.py` pins the bytes of 21 cards. It fails on any
machine that gives other bytes, and on any change that moves a pixel without a
version bump.

#### Bump-version discipline

Renders are content-addressed at `render/{template}/{hash}.{ext}` in R2 and
treated as **immutable** — the hash covers `{template, version, data}` only, so
the cache cannot notice that a renderer's *code* changed. Any edit that moves a
pixel (layout, fonts, colors, silhouette rasterization) therefore requires
bumping the renderer's `version` in the same commit. Skipping the bump serves
stale assets forever to every caller that already cached a URL.

Bump = every existing cached render for that template is orphaned (not deleted)
and the next request re-renders under a new hash. Do not bump for changes that
cannot alter bytes (docstrings, comments, type annotations, tests).

### GPU lane (parked)

`templates/3d/hyperobject-texture.json` is the GPU-lane counterpart to
`hyperobject-card`: a FLUX.1 DEV ComfyUI graph producing seamless texture maps
for hyperobject meshes. It is a *ComfyUI workflow*, not a deterministic
renderer — it runs through `/v1/jobs/*` on a GPU worker, not `/v1/render/*`.

**Parked until the `ceq.gpu-golden-path` gate clears.** The row is seeded so
the catalogue is complete and the template is forkable, but no GPU capacity is
allocated to run it. See `docs/TEMPLATES.md` and `docs/GPU_COMPUTE_STRATEGY.md`.

### Health

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/health` | Health check |

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DATABASE_URL` | Yes | | AsyncPG connection string |
| `REDIS_URL` | Yes | | Redis connection (DB 14) |
| `JANUA_ENABLED` | No | `true` | Enable Janua auth |
| `JANUA_URL` | If auth enabled | | Janua API URL |
| `R2_ENDPOINT` | Yes | | Cloudflare R2 endpoint |
| `R2_ACCESS_KEY` | Yes | | R2 access key ID |
| `R2_SECRET_KEY` | Yes | | R2 secret access key |
| `R2_BUCKET` / `R2_BUCKET_NAME` | Yes | `ceq-assets` | R2 bucket name |
| `JOB_COMPLETION_CALLBACK_TOKEN` | Production / workers | | Shared token required for worker completion callbacks |
| `JOB_COMPLETION_DEAD_LETTER_KEY` | No | `ceq:jobs:completion:dead` | Redis list for exhausted worker completion callback payloads |
| `JOB_WEBHOOK_SECRET` | If `webhook_url` is used | | HMAC signing secret for user job completion webhooks |
| `JOB_WEBHOOK_TIMEOUT_SECONDS` | No | `5.0` | Per-attempt webhook HTTP timeout |
| `JOB_WEBHOOK_MAX_ATTEMPTS` | No | `3` | Webhook delivery attempts for retryable failures |
| `JOB_WEBHOOK_RETRY_BACKOFF_SECONDS` | No | `1.0` | Linear retry backoff base in seconds |
| `MAX_ACTIVE_JOBS_PER_USER` | No | `5` | Queued/running job cap per user; set `0` to disable |
| `JANUA_AUDIENCE` | Recommended | | Expected `aud` claim (e.g. `ceq-api`). Binds machine tokens to CEQ |
| `SERVICE_PRINCIPALS_ENABLED` | No | `true` | Accept Janua `client_credentials` (machine) tokens |
| `SERVICE_PRINCIPAL_SCOPE` | No | `ceq:render` | Scope a machine token must carry for render/jobs |
| `RATE_LIMIT_SERVICE_PRINCIPAL` | No | `100/minute` | Per-`client_id` limit for machine callers (separate bucket from humans) |

Job kinds and capability leases (RFC 0061):

- Every job has a `kind`: `comfy` (a ComfyUI graph, the default),
  `capture.journey`, `capture.stage`, `capture.page`, `edit`, `export`
  (created by productions, below) and `vectorize` (created by
  `POST /v1/vectorize`, below). The set is closed; see
  `src/ceq_api/job_kinds.py`. Only `comfy` jobs have a `workflow_id`.
- `comfy` jobs wait on Redis `ceq:jobs:pending`, as before. Every other kind
  waits on `ceq:jobs:pending:<kind>`.
- `POST /v1/worker/lease` takes `capabilities`, the kinds the worker can run,
  tried in the order listed. Omitted means `["comfy"]`, so existing workers are
  unaffected, and a CPU worker never receives a ComfyUI graph.
- A requeued or reaped job returns to the list it was claimed from.
- Nothing falls back across lists: a job of a kind no worker declares waits.
  `GET /v1/operations/status` reports `pending_jobs_by_kind`; the
  `ceq_queue_depth` metric and `redis.pending_jobs` count the `comfy` list only.
- Rolling back past this version: an older API requeues every lease onto the
  `comfy` list. Empty the non-comfy lists and leases first, and ship a route
  that creates non-comfy jobs only after this version is fully rolled out.
- Not built yet: no CPU worker exists, so a submitted production waits.

Productions (RFC 0061 Q7):

- `POST /v1/productions/` takes `{name, steps: [{step, kind, params, depends_on}]}`:
  a small graph of `capture.*`, `edit` and `export` jobs (never `comfy`).
  `GET /v1/productions/{id}` returns it with the state of each job, and
  `DELETE /v1/productions/{id}` cancels every unfinished job. A client sees
  and cancels only what it submitted.
- Callers are service clients only. The token needs the scope
  `PRODUCTION_SUBMIT_SCOPE` (`ceq:produce`; `ceq:render` and `ceq:worker` do
  not imply it) **and** the client id must be listed in
  `PRODUCTION_SUBMIT_CLIENT_IDS` (a JSON list, empty by default, which refuses
  everyone). There is no development bypass.
- A capture step's `params.url` must be `https`, on the default port, without
  credentials, and on a host listed in `PRODUCTION_ALLOWED_HOSTS` (JSON list,
  empty by default). `"enclii.dev"` matches that host only; `".madfam.io"`
  matches any subdomain and not the bare domain. The host must be a plain
  name (no IP address) and the URL plain ASCII with no backslash, whitespace
  or control character; it is stored in canonical form. Prefer exact hosts: a
  suffix entry also covers every internal subdomain of that domain.
- No other string in `params`, at any depth and for any kind, may name a
  resource by scheme (`file:`, `concat:`, `http://`, ...), start with `/`,
  `\\`, `~` or `..`, or contain a control character. This holds until each kind
  has a declared parameter contract. Ordinary text such as `"Intro: hello"` or
  `"16:9"` passes; `"Note:x"` (no space after the colon) does not.
- **This is a submit-time check only.** It does not constrain redirects or
  what a page loads. The CPU worker must enforce the same host list on every
  request it makes before it runs inside the cluster.
- Steps with no dependency are queued at once. Every other step waits in the
  database (`released_at` null) until the steps it names have completed, then
  is queued with their outputs under `input.inputs[<step>]`.
- If a step fails or is cancelled, the steps that needed it are cancelled with
  the reason in `error`. Other branches carry on.
- Limits: `PRODUCTION_MAX_JOBS` (20) steps, `PRODUCTION_MAX_ACTIVE_PER_CLIENT`
  (10) unfinished productions per client, 16 KB of `params` per step.
- Delivery is at least once: a step may be queued twice if the API fails
  between queueing and commit. Outputs upsert, so a repeat is safe.
- A dependent step is handed only outputs whose `storage_uri` starts with
  `r2://<bucket>/outputs/<job_id>/`, the form the upload route mints. Once a production job is terminal, a later
  report with a different status is recorded and ignored.
- Reading a production also repairs it: a step that was ready but never
  queued is queued then.
- Known gaps: a job dead-lettered by the lease reaper (not by an explicit
  `/fail`) is not marked failed in the database, so the steps after it keep
  waiting until the production is cancelled. Any `ceq:worker` client can lease
  any kind it declares; capabilities are not yet bound to clients. The routes
  have no rate limit beyond the per-client cap, which concurrent submits can
  exceed by a few.

Vectorize (image → SVG, Unlimited-SVG; full contract in
[`docs/VECTORIZE.md`](../../docs/VECTORIZE.md)):

- `POST /v1/vectorize` takes one PNG, JPEG or WebP upload (`file`) and the
  form fields `temperature` (0–1, default 0) and `max_new_tokens`. It stores
  the image once at `inputs/vectorize/<sha256>.<ext>` and queues a `vectorize`
  job (`202`); poll `GET /v1/jobs/{id}`. The output is one sanitized
  `image/svg+xml` file. `GET /v1/vectorize/info` reports whether it is on and
  its limits.
- **Off by default** (`VECTORIZE_ENABLED=false`, the route answers `503`):
  switch it on only once a worker leases the `vectorize` kind.
- An identical request from the same caller at temperature 0 returns the
  earlier job (`200`, `reused: true`) instead of a new run.
- The image is checked from its header (format, frames, sides, pixel count)
  before any pixel is decoded. `vectorize` is never a production step.
- `POST /v1/worker/jobs/{id}/download-url` signs, for a `vectorize` job, only
  that job's own `source_uri` under `inputs/vectorize/`.


Worker completion callback notes:

- Workers retry retryable `POST /v1/jobs/{job_id}/outputs/report` failures and
  write exhausted payloads to Redis `ceq:jobs:completion:dead`.
- Admins can inspect/replay/discard exhausted completion callbacks through
  `/v1/operations/completion-dead-letters`; replay uses
  `JOB_COMPLETION_CALLBACK_TOKEN` and removes the Redis item only after a
  successful upstream callback response.
- `GET /v1/operations/status` exposes admin-only acceptance signals for
  runtime secrets, Alembic revision, queue depth, processing depth, and
  completion dead-letter depth.
- `DELETE /v1/jobs/{job_id}` records `cancel_requested=true` in Redis and
  publishes a per-job cancel control message for active workers.
- Late non-cancelled worker reports cannot overwrite an already-cancelled job.
- New GPU job submissions fail with `429` when the user reaches the active
  queued/running job cap. Free/default users use `MAX_ACTIVE_JOBS_PER_USER`;
  the `ceq_tier` claim's pro and studio tiers, and platform administrators
  (`is_admin` claim), use their plan-specific cap variables.
- `outputs` has a DB-level uniqueness guard on `(job_id, storage_uri)`.
- `/metrics` includes CEQ counters for worker completion reports, output
  persistence, cancellations, dead-letter replay outcomes, and user webhook
  delivery outcomes.

### Example .env

```bash
# Database (Ubicloud PostgreSQL)
DATABASE_URL=postgresql+asyncpg://ceq:password@host:5432/ceq_production

# Redis (DB 14 per PORT_ALLOCATION.md)
REDIS_URL=redis://:password@localhost:6379/14

# Janua Authentication
JANUA_ENABLED=true
JANUA_URL=https://api.janua.dev

# Cloudflare R2 Storage
R2_ENDPOINT=https://12f1353f7819865c56161ce00297668e.r2.cloudflarestorage.com
R2_ACCESS_KEY=your-r2-access-key-id
R2_SECRET_KEY=your-secret-key
R2_BUCKET=ceq-assets
# R2_BUCKET_NAME=ceq-assets also works and is used by k8s secrets.

# Worker completion callback
JOB_COMPLETION_CALLBACK_TOKEN=dev-shared-worker-callback-token

# User job completion webhooks
JOB_WEBHOOK_SECRET=dev-shared-user-webhook-secret
```

## Database Migrations

```bash
# Create new migration
alembic revision --autogenerate -m "description"

# Apply migrations
alembic upgrade head

# Rollback one step
alembic downgrade -1
```

## Project Structure

```
apps/api/
├── src/ceq_api/
│   ├── main.py           # FastAPI application entry
│   ├── config.py         # Settings and environment
│   ├── models/           # SQLAlchemy models
│   ├── schemas/          # Pydantic schemas
│   ├── routers/          # API route handlers
│   ├── services/         # Business logic
│   │   ├── execution.py  # Workflow execution
│   │   ├── storage.py    # R2 storage
│   │   └── queue.py      # Redis queue
│   └── dependencies/     # FastAPI dependencies
├── alembic/              # Database migrations
├── tests/                # Test suite
└── pyproject.toml        # Package configuration
```

## Authentication

CEQ uses Janua for authentication:

```python
from fastapi import Depends
from ceq_api.dependencies.auth import get_current_user

@router.get("/protected")
async def protected_route(user = Depends(get_current_user)):
    return {"user_id": user.id}
```

JWT tokens are validated against Janua's JWKS endpoint first, then Janua fallback
endpoints are used when JWKS is unavailable, claims are malformed, or token
claims need normalization.

Role claim handling is intentionally defensive:

- `roles` and `role` claims are both accepted.
- Single string roles (for example `"Admin"`) and iterable role claims are
  normalized into a list.
- Role normalization lowercases values and converts underscores to hyphens (for
- example `"Studio_Admin"` → `"studio-admin"`) before entitlement checks.
- Paid access comes only from CEQ's **own** tier
  (`ceq_api/auth/ceq_tier.py`): the `ceq_tier` claim, else a `ceq:<tier>`
  entry in `madfam_entitled_products`, else the free `creator` tier.
  `pro_artist` and `studio` (the Dhanam catalog tiers `ceq_pro_artist` and
  `ceq_studio`) map to the Pro and Studio gates; `madfam` marks a MADFAM
  operator. Unknown values fail closed to `creator`. The generic `tier`,
  `plan`, `plan_id`, `subscription`, `subscription_tier` and `entitlements`
  claims are never read: they describe whatever product the organization
  pays for, not CEQ.

### Service principals (machine-to-machine)

Batch and machine callers cannot hold a browser session, so they authenticate
with a Janua **`client_credentials`** token instead of a user JWT (ADR-006 — the
same edge pattern as fashion-cabinet → yantra4d). The full operator recipe is
[`docs/SERVICE_CREDENTIALS.md`](../../docs/SERVICE_CREDENTIALS.md).

Accepted claim shape (emitted by Janua's `_get_client_credentials_claims`):

| Claim | Value |
|-------|-------|
| `sub` | `service-account:<client_id>` — **not** a UUID |
| `client_id` | the confidential client's id |
| `token_use` | `client_credentials` |
| `actor_type` | `service_account` |
| `scope` | space-delimited; must include `SERVICE_PRINCIPAL_SCOPE` |
| `aud` | must equal `JANUA_AUDIENCE` |
| `ceq_tier` | `madfam`, emitted for any `ceq:`-namespaced scope |
| `roles` | `["service_account"]` |

Two dependencies express the split:

- `get_current_user` — **humans only.** A machine token here is a **403**.
  Backs workflows, assets, credits, outputs, operations, and template
  fork/run.
- `get_service_or_user` — humans **or** service principals. Backs
  `/v1/render/*` and `/v1/jobs/*`. A machine token missing the required scope
  is a **403** (it authenticated, it is just not authorized), not a 401.

A service principal has no user-table row. `JanuaUser.id` is a deterministic
**UUIDv5 of the client_id**, so a re-minted token (service tokens live ~1h and
are re-minted ~60s before expiry) maps to the same principal and the driver's
own jobs stay visible to it across refreshes. Job/output ownership checks
(`job.user_id == user.id`) therefore isolate each machine client to its own
namespace for free.

Quotas and entitlements: a service principal carries
`roles: ["service_account"]`. Its tier is read only from `ceq_tier` (never the
organization's generic `tier`). An operator client's `ceq_tier: "madfam"`
becomes the `ceq:madfam` entitlement, which no gate rewards today, so it lands
on the free tier's job cap and premium-template gating still fails closed. A
client bound to an organization that bought CEQ gets that organization's CEQ
tier.

Rate limiting uses a **separate bucket**: machine callers key on
`service:<client_id>`, humans on `user:<uuid>`. A backfill therefore cannot
evict human callers from their bucket. See `RATE_LIMIT_SERVICE_PRINCIPAL`.

## Monetization gating (InterestGate)

CEQ is still pre-checkout, but premium template execution now has an API-side
guard. Templates tagged `pro` or `premium` require a paid/admin Janua role or a
supported entitlement claim for direct template `fork`/`run`, synthesis-selected
premium templates, and premium-origin workflow runs.

The studio still uses the **InterestGate** pattern for demand capture: gated UI
is wrapped in `<InterestGate featureKey="..." variant="overlay">` (see
`apps/studio/src/components/InterestGate.tsx`), which shows an email-capture
form. InterestGate does not add checkout to `/v1/render/*`, but the render API
itself is still Janua-authenticated in production. Live public checks on
2026-06-01 returned 401 for unauthenticated `/v1/render/card`.

### Endpoint

| Method | Endpoint | Auth | Rate limit | Description |
|--------|----------|------|-----------|-------------|
| `POST` | `/v1/interest/` | optional bearer token | 10/hour per IP | Capture email + feature_key (+ optional wishlist) |

The person's number (`janua_user_id`) comes from the verified token. Without a
valid token the request is still accepted and no number is stored or sent to the
CRM. A `janua_user_id` in the body is ignored.

Responses:
- `201 Created` `{"status": "registered"}` — first capture for `(email, feature_key)`
- `200 OK` `{"status": "already_registered"}` — duplicate; backfills missing fields
- `400/422` — invalid email or unknown `feature_key`
- `429` — rate limit exceeded
- `503` — capture disabled (`INTEREST_ENABLED=false`)

Allowed `feature_key` values are listed in
`apps/api/src/ceq_api/routers/interest.py::ALLOWED_FEATURES`. Add new keys
there when you wire up new gates and keep them in sync with
`apps/studio/src/lib/feature-labels.ts`.

### Storage

Captures land in the `feature_interest` table (see migration
`8a3f1c4e5d20_add_feature_interest.py` and model
`ceq_api/models/feature_interest.py`). Indexed on `(email, feature_key)` for
the upsert lookup and on `(feature_key, created_at)` for analytics.

### CRM dispatch

On every successful **new** registration the API enqueues a
`dispatch_interest_to_crm` background task that POSTs an HMAC-SHA256-signed
payload to `CRM_WEBHOOK_URL`. When either `CRM_WEBHOOK_URL` or
`CRM_WEBHOOK_SECRET` is unset, the dispatch is a silent no-op — the DB row
is still the source of truth. Phynd-CRM receives:

```json
{
  "event": "interest.created",
  "timestamp": "2026-04-25T12:00:00+00:00",
  "source": "ceq",
  "data": {
    "email": "user@example.com",
    "feature_key": "premium_render",
    "wishlist": {"text": "..."} ,
    "janua_user_id": null,
    "source_page": "templates/3d",
    "created_at": "2026-04-25T12:00:00+00:00"
  }
}
```

Verify with:

```python
expected = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()
assert request.headers["X-Webhook-Signature"] == f"sha256={expected}"
```

### Environment

| Variable | Default | Notes |
|----------|---------|-------|
| `INTEREST_ENABLED` | `true` | Set to `false` to hard-disable capture (returns 503) |
| `CRM_WEBHOOK_URL` | `""` | e.g. `https://crm.madfam.io/api/webhooks/ceq`. Empty = no-op |
| `CRM_WEBHOOK_SECRET` | `""` | 32-byte hex secret shared with Phynd-CRM. Empty = no-op |
| `CRM_WEBHOOK_TIMEOUT_SECONDS` | `5.0` | Per-request HTTP timeout |
| `RENDER_CREDIT_DEBITS_ENABLED` | `false` | Enable credit debit enforcement on `/v1/render/*` cache misses |
| `RENDER_CREDIT_COST_CARD` | `5` | Credit cost for card/thumbnail cache misses |
| `RENDER_CREDIT_COST_AUDIO` | `3` | Credit cost for audio cache misses |
| `RENDER_CREDIT_COST_3D` | `10` | Credit cost for 3D cache misses |
| `GPU_JOB_CREDIT_DEBITS_ENABLED` | `false` | Enable credit debit/refund enforcement for GPU job submissions |
| `GPU_JOB_CREDIT_COST_IMAGE` | `25` | Credit cost for image/social GPU jobs |
| `GPU_JOB_CREDIT_COST_VIDEO` | `75` | Credit cost for video GPU jobs |
| `GPU_JOB_CREDIT_COST_3D` | `50` | Credit cost for 3D/synthesis GPU jobs |
| `GPU_JOB_CREDIT_COST_DEFAULT` | `25` | Fallback GPU job credit cost |
| `MAX_ACTIVE_JOBS_PRO` | `10` | Active queued/running GPU jobs for `pro`/`premium` roles |
| `MAX_ACTIVE_JOBS_STUDIO` | `25` | Active queued/running GPU jobs for `studio` roles |
| `MAX_ACTIVE_JOBS_ADMIN` | `0` | Admin active-job cap; `0` disables the cap |

### Flipping to paid checkout later

When WTP signal is sufficient and billing is wired up:

1. Replace `<InterestGate>` wrappers in the studio with a real checkout/tier
   gate (e.g. a `<TierGate>` similar to tezca's pattern).
2. Connect Dhanam checkout to the credit ledger, fund balances, and enable
   render/GPU debit flags for paid cohorts.
3. Keep `POST /v1/interest/` available as a **fallback** for "not ready to
   buy" users — it's still useful WTP signal post-launch.
4. Migrate the existing `feature_interest` rows into the CRM as a warm
   waitlist; email them announcing checkout availability.
5. Add a deprecation log line to `register_interest` when the feature_key
   has a paid SKU available, so we can spot rows that should have hit
   checkout instead.

The existing `/v1/render/*` endpoints remain stable under all gating
strategies. They are an authenticated evaluation/integration surface and the
contract Rondelio + other internal consumers depend on (see `@ceq/sdk`).

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest

# Type checking
mypy src/

# Linting
ruff check src/

# Format code
ruff format src/
```

## Docker

```bash
# Build image
docker build -t ceq-api:latest .

# Run container
docker run -p 5800:5800 --env-file .env ceq-api:latest
```

## Production Deployment

The API is deployed through the CEQ GitOps workflow: GitHub Actions builds
images, commits immutable digests to `infrastructure/k8s/kustomization.yaml`,
and ArgoCD reconciles production. Routine production operations are Enclii-first.
See [docs/PRODUCTION_DEPLOYMENT.md](../../docs/PRODUCTION_DEPLOYMENT.md).

```bash
# Break-glass only if Enclii or the operations API is unavailable:
kubectl get pods -n ceq -l app=ceq-api
kubectl logs -n ceq deployment/ceq-api
kubectl port-forward -n ceq deployment/ceq-api 5800:5800
```

## License

AGPL-3.0-only — see the repository root [LICENSE](../../LICENSE)
(RFC 0024 P1.4; the `@ceq/sdk` client package is separately MIT-licensed).
