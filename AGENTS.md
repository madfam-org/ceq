# Ceq Agent Operating Guide

> [!IMPORTANT]
> MADFAM-ENCLII-FIRST-LEGACY-RAW v1: This document contains legacy raw infrastructure command examples.
> Routine production operations must use Enclii web, API, or CLI. Treat raw
> `kubectl`, `helm`, SSH, provider CLI/API, `docker exec`, and direct container
> access as platform bootstrap or documented break-glass only, and record any
> missing Enclii adapter gap.


<!-- MADFAM-AGENTS-CANONICAL v1 -->

This is the canonical instruction file for Claude, Codex, and any other LLM
agent working in this repository. `CLAUDE.md` is kept only as a compatibility
redirect and should not become the source of truth again.

## Required operating doctrine

- Read this file before making repo changes.
- Prefer existing repo conventions, scripts, and docs over introducing new
  patterns.
- Preserve user work and never revert unrelated changes.
- Treat production operations as Enclii-first: use Enclii web, API, or CLI for
  provisioning, deployment, observability, domains, secrets, provider
  operations, scaling, rollback, and remediation.
- Use direct `kubectl`, `helm`, SSH, provider CLIs/APIs, `docker exec`, or
  direct container access only for platform bootstrap or documented break-glass
  emergencies when Enclii is unavailable or lacks an implemented adapter.
- Record any missing Enclii adapter gap instead of normalizing raw production
  access in docs or runbooks.

## Repo entrypoints

- `README.md`
- `ECOSYSTEM.md`
- `docs/`
- `.github/workflows/`

## Current documentation truth

- `docs/README.md` is the documentation map and precedence guide.
- `docs/CEQ_CODEBASE_AUDIT_WRAPUP_2026-06-02.md` is the current audit wrap-up.
- `docs/DOCS_EVIDENCE_AUDIT_2026-06-02.md` is the current evidence-backed
  production snapshot.
- Older imported or session-specific sections below are historical context when
  they conflict with the latest evidence audit.
- Open engineering items and owner decisions live in ONE list:
  [`docs/CEQ_STABILITY_ROADMAP.md` → Pending work](./docs/CEQ_STABILITY_ROADMAP.md#pending-work-current). The
  "Known Issues" sections at the end of this file are a closed historical record.
- Studio runs Next.js 15.5.29 with React 19.3 (#97; 15.5.29 since #109).

## LLM context files

- `llms.txt` is the compact context index.
- `llms-full.txt` is the durable full-context map and operating contract.
- `AGENTS.md` is canonical for agent instructions.
- `CLAUDE.md` redirects here for Claude compatibility.

## Maintenance

Regenerate or repair these files with
`internal-devops/scripts/sync-agent-docs.py` from the labspace ecosystem.

---

## Legacy CLAUDE.md guidance imported on 2026-05-13

<!-- BEGIN LEGACY_CLAUDE_IMPORT -->

# CLAUDE.md - ceq Repository Instructions

> **ceq** — Creative Entropy Quantized
> *The Skunkworks Terminal for the Generative Avant-Garde*

## Project Overview

**ceq** is a ComfyUI wrapper designed for MADFAM's content production needs. It wraps the raw power of ComfyUI with a streamlined, hacker-centric interface while maintaining full access to the underlying node system.

| Property | Value |
|----------|-------|
| **Domain** | ceq.lol |
| **Port Block** | 5800-5899 |
| **Status** | Live (api.ceq.lol + ceq.lol serving; render pipeline shipped 2026-04-19) |
| **Philosophy** | Wrestling order from the chaos of latent space |

## Current Deployment Status (2026-04-19)

| Component | Status | Notes |
|-----------|--------|-------|
| ceq.lol (landing/demo) | Live | 2 pods Running in `ceq` namespace |
| app.ceq.lol (studio) | Live + auth-gated | No-cookie gate verified; Janua registered; token route accepts client secret; browser proof pending |
| api.ceq.lol (api) | Live | 2 pods Running |
| `/v1/render/*` pipeline | Shipped | Card renderer + R2 cache + @ceq/sdk (62fcfe9) |
| `/v1/vectorize` (image → SVG, Unlimited-SVG) | Deployed 2026-12-06, switched off | ceq#114; no worker yet; see [`docs/VECTORIZE.md`](./docs/VECTORIZE.md) |
| Janua OAuth Client | Registered 2026-05-23 | Studio token route accepted client secret on 2026-06-01; browser proof pending |
| Cloudflare R2 Bucket | Live | `ceq-assets` — render cache under `render/{template}/{hash}.{ext}` |
| Cloudflare Tunnel | Configured | Routes for ceq.lol, api.ceq.lol, ws.ceq.lol |

## Asset-pillar surface (shipped 2026-04-19)

`POST /v1/render/card`, `/thumbnail`, `/audio`, `/3d`, `GET /v1/render/templates` — deterministic, content-addressed, R2-cached. Identical inputs always return the same URL. See `apps/api/README.md#render-generative-assets` for the full contract.

Built-in templates (as of 2026-04-19):

| Endpoint | Template | Output | Notes |
|---|---|---|---|
| `/v1/render/card` | `card-standard` | 512×768 PNG | Pillow-rendered card thumbnail |
| `/v1/render/audio` | `tone-beep` | 16-bit PCM WAV @ 22.05kHz | Parametric sine + ADSR envelope (stdlib) |
| `/v1/render/3d` | `card-plate` | GLB (glTF 2.0 binary) | Parametric rounded-rectangle plate (stdlib writer) |

Client: `@ceq/sdk` (`packages/sdk/`) — `CeqClient.renderCard/renderAudio/render3D({...})` for JS/TS consumers. First external consumer: Rondelio's stratum-tcg cartridge (`services/simulator/cartridges/stratum-tcg/scripts/generate_art.py`, `--provider ceq`).

## Architecture

```
ceq/
├── apps/
│   ├── studio/       # Next.js 15 frontend (port 5801)
│   ├── api/          # FastAPI orchestration (port 5800)
│   └── workers/      # ComfyUI GPU workers (ports 5810-5819)
├── packages/
│   ├── ui/           # Shared ceq UI components
│   ├── workflow-types/ # TypeScript workflow types
│   └── sdk/          # ceq SDK for integrations
├── templates/
│   ├── social/       # Social media content workflows
│   ├── video/        # Video clone workflows
│   └── 3d/           # 3D rendering workflows
├── infrastructure/
│   └── k8s/          # Kubernetes manifests
└── docs/
    ├── PRD.md        # Product Requirements Document
    └── PRODUCTION_DEPLOYMENT.md  # Deployment guide
```

## Tech Stack

| Layer | Technology | Notes |
|-------|------------|-------|
| Frontend | Next.js 15 (React 19), shadcn/ui, Zustand | Dark mode only |
| API | FastAPI, SQLAlchemy, Pydantic v2 | Python 3.11+ |
| Workers | Python, comfy_runner | Vast.ai (current), Furnace (future) |
| Queue | Redis | Job queue, real-time updates (DB 14) |
| Database | PostgreSQL | Via Enclii shared infra |
| Storage | Cloudflare R2 | Assets and outputs (`ceq-assets` bucket) |
| Auth | Janua | @janua/react-sdk |
| Hosting | Enclii | k3s on Hetzner via Cloudflare Tunnel |

## Dependencies

### Internal MADFAM Services

| Service | Domain | Purpose |
|---------|--------|---------|
| Janua | auth.madfam.io | Authentication and user management |
| Enclii | app.enclii.dev | Platform hosting and deployment |
| Furnace | (future) | GPU compute scheduling |

### External Services

| Service | Purpose | Status |
|---------|---------|--------|
| Cloudflare R2 | Asset and output storage | Ready (`ceq-assets`) |
| Redis | Job queue and caching (DB 14) | Live (`/ready` reports `redis: ok` on 2026-06-01) |
| PostgreSQL | Metadata storage | Live (`/ready` reports `database: ok` on 2026-06-01) |
| Vast.ai | GPU workers (current) | API key required |

## Development Commands

```bash
# Install dependencies
pnpm install

# Run studio locally (port 5801)
pnpm --filter @ceq/studio dev

# Run API locally (port 5800)
cd apps/api
source .venv/bin/activate
uvicorn ceq_api.main:app --port 5800 --reload

# Run worker (requires GPU and Vast.ai API key)
cd apps/workers
python -m ceq_worker.orchestrator

# Build all
pnpm build

# Type check
pnpm typecheck

# Studio unit tests
pnpm --filter @ceq/studio test

# Studio auth E2E (mock Janua on 127.0.0.1:5999; requires Playwright Chromium)
cd apps/studio && pnpm exec playwright install chromium && pnpm test:e2e

# Studio standalone response-header smoke (after `pnpm --filter @ceq/studio build`)
bash scripts/studio-standalone-header-smoke.sh

# Studio Docker smoke (after building the studio image)
bash scripts/studio-docker-smoke.sh ceq-studio:local

# Public production smoke (read-only; includes the /_next/image 404 check)
CEQ_PUBLIC_ONLY=true bash scripts/production-smoke.sh
```

## Studio security invariant: Next image optimizer off

`apps/studio` (Next 15.5.29) ships with `images.unoptimized: true` in **every**
environment (#93, GHSA-2xp9-vwfh-vxw4, which has no 14.x fix). Before #93 it was
true only in development. The posture was kept unchanged through the move from
14.2.35 to 15.5.27. `/_next/image` therefore answers **404** before it
reads a parameter or fetches anything, and `<Image>` renders a plain `<img>`
with its original `src`. `remotePatterns` lists only the exact origins the app's
images come from: HTTPS, a `pathname` on every entry, no `*` in any hostname and
no `domains`. Re-enabling resizing means a custom CDN `loader`, not flipping the
flag back. Four layers enforce it:

1. `apps/studio/__tests__/next-config-images.test.ts` (vitest, CI job
   "Studio · lint + typecheck + vitest") evaluates the config under
   `NODE_ENV=production|development|test` and checks the allow-list shape.
2. `scripts/studio-standalone-header-smoke.sh` check 6 (same CI job) boots the
   built standalone server and expects `GET /_next/image` → 404.
3. `scripts/production-smoke.sh` (public mode too) expects 404 from
   `/_next/image` on both `ceq.lol` and `app.ceq.lol`.
4. This section. Change the test, the config and this text together.

## Search engines and crawlers: `app.ceq.lol` out, `ceq.lol` in

One Studio process serves both hosts, so everything here depends on the `Host`.

- **`app.ceq.lol`: every response carries `X-Robots-Tag: noindex, nofollow`**,
  the redirect to login, JSON, static files and 404s included. It is set in
  `apps/studio/server-entry.mjs`, the only layer that sees every response:
  the middleware skips `/_next/static`, and `headers()` in `next.config.mjs`
  misses the 308s Next answers by itself. `next dev` and `next start` do not go
  through that file, so the header is absent there.
- **`app.ceq.lol/robots.txt`** is served by `src/middleware.ts` from
  `src/lib/app-host-robots.ts`. It leaves `User-agent: *` open on purpose: a
  crawler must fetch a page to read the noindex header. It closes the host to
  the nine AI crawlers of ruling R40.
- **`ceq.lol` never carries the header.** Its `/robots.txt` is Cloudflare's
  managed file, not ours: the origin answers 404 there and must keep doing so.
  On the app host Cloudflare puts that same managed block before our text.

Pinned by `apps/studio/__tests__/noindex-app-host.test.ts` and checks 7 and 8 of
`scripts/studio-standalone-header-smoke.sh`. After a deploy,
`curl -sI https://app.ceq.lol/ | grep -i x-robots-tag` must print the header and
the same command on `https://ceq.lol/` must print nothing.

## Studio smoke scripts and the log-read rule

- `scripts/studio-docker-smoke.sh <image>` runs in CI ("Studio · Docker smoke")
  and in `deploy.yaml` before the Studio image is pushed. It proves the image
  starts the filtered entrypoint and does not publish `x-middleware-rewrite`.
- **It reads the container log once** (#95):
  `container_logs="$(docker logs "$CID" 2>&1 || true)"`, then greps that text.
  The old form, `docker logs "$CID" | grep -q …` under `set -euo pipefail`,
  gave false negatives. `grep -q` exits on its first match, `docker logs` dies
  of SIGPIPE (141), and `pipefail` reports the pipeline as failed. The deploy
  run for `3e7c9c74` failed "no filter boot line" right after printing that very
  line. Whether it fires depends on log size and timing, which is why PR CI
  passed. Do not reintroduce `<producer> | grep -q` in a `pipefail` script.
  Capture the output first, or use `grep -q … <<<"$var"`.
- `scripts/studio-standalone-header-smoke.sh` needs no Docker and proves the
  server itself does not leak the header (see its header comment for the eight
  checks).

## CI runners

GitHub-hosted jobs are pinned to `ubuntu-24.04` (#94), ahead of `ubuntu-latest`
moving to Ubuntu 26 on 2026-10-19. Do not switch them back to `ubuntu-latest`.

## Authentication Configuration

### Production OAuth Client (Registration Required)

| Property | Value |
|----------|-------|
| **Client Name** | CEQ Studio |
| **Client ID** | `jnc_2EJwBz8xGVsGYOO2r3ck5CJH7YrQw4Yk` |
| **Grant Types** | authorization_code, refresh_token |
| **Scopes** | openid, profile, email |
| **Redirect URIs** | `https://app.ceq.lol/auth/callback`, `http://localhost:5801/auth/callback` |

Live Janua verification on 2026-05-23: OAuth client `jnc_2EJwBz8xGVsGYOO2r3ck5CJH7YrQw4Yk`
is registered (authorize 302). Repo/prod audit on 2026-06-01 confirmed the
Studio token route reaches Janua as an accepted client (`invalid_grant` for a
bogus code). CEQ operators still need real browser login proof before declaring
login healthy. See `docs/JANUA_OPERATOR.md`.

### Usage in Code

```typescript
// apps/studio - JanuaProvider configuration
<JanuaProvider
  domain="auth.madfam.io"
  clientId="jnc_2EJwBz8xGVsGYOO2r3ck5CJH7YrQw4Yk"
  redirectUri="https://app.ceq.lol/auth/callback"
/>
```

## Environment Variables

### API (apps/api/.env)

Production values come from Vault `secret/ceq`, synced into the `ceq-secrets`
Secret by `infrastructure/k8s/external-secret.yaml`. Never paste a credential
value into a doc, an access key ID included.

```bash
DATABASE_URL=postgresql+asyncpg://ceq:PASSWORD@HOST:5432/ceq_production
REDIS_URL=redis://:PASSWORD@redis-0.redis-headless.enclii-production.svc.cluster.local:6379/14
R2_ENDPOINT=https://12f1353f7819865c56161ce00297668e.r2.cloudflarestorage.com
R2_ACCESS_KEY=<from Vault secret/ceq via the ceq-secrets ExternalSecret>
R2_SECRET_KEY=<from-secrets.local.yaml>
R2_BUCKET=ceq-assets
JANUA_URL=https://api.janua.dev
```

### Studio (apps/studio/.env.local)
```bash
NEXT_PUBLIC_API_URL=https://api.ceq.lol
NEXT_PUBLIC_WS_URL=wss://ws.ceq.lol
NEXT_PUBLIC_JANUA_DOMAIN=auth.madfam.io
NEXT_PUBLIC_JANUA_CLIENT_ID=jnc_2EJwBz8xGVsGYOO2r3ck5CJH7YrQw4Yk
```

## Key Files

| File | Purpose |
|------|---------|
| `apps/api/src/ceq_api/main.py` | FastAPI entrypoint |
| `apps/studio/app/layout.tsx` | Root layout with providers |
| `apps/workers/src/ceq_worker/handler.py` | GPU job handler |
| `infrastructure/k8s/secrets.yaml` | Production secrets template |
| `infrastructure/k8s/kustomization.yaml` | K8s deployment manifest |

## Code Conventions

### Python (API + Workers)

```python
# FastAPI patterns
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/v1/workflows", tags=["workflows"])

class WorkflowCreate(BaseModel):
    name: str
    workflow_json: dict

@router.post("/")
async def create_workflow(data: WorkflowCreate, user: User = Depends(get_current_user)):
    ...
```

### TypeScript (Studio)

```typescript
// Next.js 15 app router patterns
// File: apps/studio/app/workflows/page.tsx
import { WorkflowList } from '@/components/workflow-list';
import { getWorkflows } from '@/lib/api';

export default async function WorkflowsPage() {
  const workflows = await getWorkflows();
  return <WorkflowList workflows={workflows} />;
}
```

### UI Patterns

- **Dark mode only**: No light mode toggle
- **Keyboard-first**: All primary actions have shortcuts
- **Terminal aesthetic**: Monospace fonts, minimal chrome

### Brand Voice in Code

```typescript
// Loading states
const LOADING_MESSAGES = [
  "Quantizing entropy...",
  "Traversing latent space...",
  "Distilling chaos...",
];

// Success states
const SUCCESS_MESSAGES = [
  "Signal acquired.",
  "Materialized.",
  "Entropy contained.",
];

// Error states
const ERROR_MESSAGES = [
  "Chaos won this round. Retry?",
  "Latent space turbulence detected.",
  "Signal lost in the noise.",
];
```

## Kubernetes Deployment

### Production deploys: GitOps via ArgoCD (since 2026-04-28, ceq#16)

CEQ deploys through the same auto-digest GitOps loop as the rest of the
MADFAM ecosystem. `.github/workflows/deploy.yaml` builds + pushes images
to GHCR, resolves each manifest-list digest via
`docker buildx imagetools inspect` (NOT `docker manifest inspect | jq`
— that returns null on multi-arch, see enclii#136), then commits the
new digests to `infrastructure/k8s/kustomization.yaml` as
`madfam-deploy-bot`. ArgoCD's `ceq-services` application picks up the
new digests within ~3 min.

**No `kubectl apply` from CI.** ARC runner pods are NetworkPolicy-isolated
from the kube-apiserver (verified 2026-04-28); direct cluster access from
inside a runner returns exit 7. The GitOps loop is the only deploy path.

**Image-name convention:** all three production images use dash-form:
`ghcr.io/madfam-org/ceq-{api,studio,worker}`. Earlier manifests had a
mix (`ghcr.io/madfam/ceq-api`, `ghcr.io/madfam-org/ceq/studio`); fixed
to dash-form in the GitOps refactor PR. New manifests should match.

**Database migrations** run as a Job with `argocd.argoproj.io/hook: PreSync`
+ `hook-delete-policy: BeforeHookCreation`, so each ArgoCD sync runs
`alembic upgrade head` before the Deployments roll. `seed-templates-job.yaml`
is a manual one-shot, intentionally excluded from the kustomize bundle.

### Bootstrap (first-time only)

```bash
# Namespace + secrets are operator-only; runners can't reach the API.
ssh ssh.madfam.io
sudo k3s kubectl apply -f infrastructure/k8s/namespace.yaml
sudo k3s kubectl apply -f infrastructure/k8s/secrets.local.yaml
```

After that, ArgoCD owns the rollout.

### Manual one-shots (operator)

```bash
# Re-seed templates after a fresh DB:
ssh ssh.madfam.io
sudo k3s kubectl apply -f infrastructure/k8s/seed-templates-job.yaml

# Force a re-migration (delete + ArgoCD will recreate the PreSync Job):
sudo k3s kubectl -n ceq delete job ceq-db-migrate
```

### Verify

```bash
ssh ssh.madfam.io
sudo k3s kubectl -n ceq get pods
sudo k3s kubectl -n ceq logs deployment/ceq-api
```

## Important Notes

1. **ComfyUI Integration**: Uses `comfy_runner` for headless execution, not the ComfyUI web UI
2. **GPU Scheduling**: Workers run on Vast.ai (current) or Furnace (future), never direct GPU access
3. **Asset Storage**: All models, outputs, and assets are stored in R2 (`ceq-assets` bucket)
4. **Real-time Updates**: Job progress via WebSocket on port 5820
5. **Redis DB**: CEQ uses Redis DB 14 per PORT_ALLOCATION.md

## Troubleshooting

### API not starting
```bash
kubectl logs -n ceq deployment/ceq-api
```

### Database connection issues
```bash
# Verify DATABASE_URL format - must use asyncpg:
# postgresql+asyncpg:// (not postgres://)
```

### Auth callback not working
1. Verify redirect URI in Janua matches exactly
2. Check CORS allowed origins in API
3. Verify client_id matches: `jnc_2EJwBz8xGVsGYOO2r3ck5CJH7YrQw4Yk`

### Cloudflared tunnel issues
```bash
kubectl logs -n ceq deployment/cloudflared
```

## Pricing + PMF

- **Pricing source-of-truth**: `internal-devops/decisions/2026-04-25-tulana-ecosystem-pricing.md`. CEQ tiers per Tulana intel: Creator $0 (100 credits/mo) / Pro Artist 349 MXN (2K credits) / Studio 1,299 MXN (10K credits). **Confidence: low** — DeepInfra inference cost basis is volatile, so InterestGate is the active gating pattern (ceq#11) rather than a paywall. Locks in via PMF Score per RFC 0013.
- **Monetization gating**: `apps/api/src/ceq_api/routers/interest.py` + `apps/studio/src/components/InterestGate.tsx`. Premium-tagged templates (`Template.tags` includes 'pro' or 'premium') show overlay InterestGate for free users; data captured in `feature_interest` table → CRM webhook → Phynd-CRM. Switches to checkout when `recommended_action` from Tulana flips.
- **PMF measurement**: per RFC 0013, NPS + Sean Ellis + retention via `@madfam/pmf-widget` → Tulana `/v1/pmf/*` endpoints.

## Related Documentation

- [README.md](./README.md) - Project overview and quick start
- [docs/PRD.md](./docs/PRD.md) - Full product requirements
- [docs/PRODUCTION_DEPLOYMENT.md](./docs/PRODUCTION_DEPLOYMENT.md) - Deployment checklist
- [docs/CEQ_IDENTITY_AND_DEMO_WRAPUP.md](./docs/CEQ_IDENTITY_AND_DEMO_WRAPUP.md) - Session wrap-up and doc index
- [docs/GA_DEMO_DEFINITION.md](./docs/GA_DEMO_DEFINITION.md) - Capped GA demo scope and acceptance
- [docs/COMMERCIAL_GA_REMEDIATION_PLAN.md](./docs/COMMERCIAL_GA_REMEDIATION_PLAN.md) - Commercial GA remediation tracks and paid launch gates
- [docs/CEQ_STABILITY_ROADMAP.md](./docs/CEQ_STABILITY_ROADMAP.md) - Stabilization phases and smoke matrix
- [docs/JANUA_OPERATOR.md](./docs/JANUA_OPERATOR.md) - CEQ-side Janua operator checklist
- [docs/JANUA_AGENT_HANDOFF.md](./docs/JANUA_AGENT_HANDOFF.md) - Janua-side agent handoff
- [Enclii GitOps](https://github.com/madfam-org/enclii/blob/main/docs/infrastructure/GITOPS.md) - Platform deploy model (ArgoCD, digests)

## Related repositories and contracts

- **Janua (identity):** the API validates RS256 tokens against Janua's JWKS
  (`PyJWT[crypto]`). Issuer, audience and `kid` rules:
  https://github.com/madfam-org/janua/blob/main/docs/guides/ECOSYSTEM_INTEGRATION.md.
  Machine-to-machine consumers use Janua service tokens:
  https://github.com/madfam-org/janua/blob/main/docs/service-tokens.md
  (CEQ's side: `docs/SERVICE_CREDENTIALS.md`).
- **Enclii (deploy platform):** GitOps/ArgoCD
  https://github.com/madfam-org/enclii/blob/main/docs/infrastructure/GITOPS.md,
  signed digests
  https://github.com/madfam-org/enclii/blob/main/docs/runbooks/SIGNED_GITOPS_DIGESTS.md,
  admission policies
  https://github.com/madfam-org/enclii/blob/main/docs/infrastructure/KYVERNO_POLICIES.md.
- **Render API consumers** (for example the tabletop and capture products) call
  `/v1/render/*` per [`docs/API.md`](./docs/API.md) or through `@ceq/sdk`
  ([`packages/sdk/README.md`](./packages/sdk/README.md)). The contract is defined
  here; consumers link to it.
- Python dependency note: `apps/api` pins `sqlalchemy>=2.0,<2.1`, because 2.1
  drops greenlet from the default install and `sqlalchemy.ext.asyncio` then
  fails to import.

## Known Issues — Audit 2026-04-23

See `/Users/aldoruizluna/labspace/claudedocs/ECOSYSTEM_AUDIT_2026-04-23.md` for the full ecosystem audit.

- ~~**🔴 R1: Cloudflare tunnel token committed in plaintext**~~ — Closed 2026-04-25. The `ceq-prod` tunnel (id `0de376f0-…`) was deleted on the Cloudflare side on 2026-04-09; ceq.lol / api.ceq.lol / ws.ceq.lol now route through the main `enclii-prod` platform tunnel. The token in git was already non-functional. Removed `infrastructure/k8s/cloudflared.yaml` to eliminate the leak surface. Duplicate in `.claude/settings.local.json` is operator-local + also dead.
- ~~**🔴 T1: No CI test gate**~~ — Fixed 2026-04-23: `.github/workflows/ci.yaml` runs lint + typecheck + unit tests for api / workers / studio on every PR. Configure Branch Protection on `main` to require these checks before merge.
- **🟠 H9: OpenAPI docs likely exposed in prod** — verify `docs_url` is None when `env == "production"` on all FastAPI entrypoints.

## Known Issues — Stabilization Sweep 2026-05-04

A multi-hour stabilization run on 2026-05-04 closed several ceq-side ArgoCD-sync bugs and tightened the deploy chain. The broader infra context (a CI builder node swap that started the same session) is recorded in the private operations record (`madfam-org/internal-devops` runbooks, 2026-05-03 builder upgrade).

- ~~**🔴 ArgoCD ceq-services pointed at deleted manifest path**~~ — Closed 2026-05-04 via enclii#192. The repo had moved manifests from `infra/k8s/production/` to `infrastructure/k8s/` in PR ceq#20 but ArgoCD's project config still pointed at the old path → `ComparisonError: app path does not exist`. Updated to track `infrastructure/k8s/`.
- ~~**🔴 db-migrate-job blocked by Kyverno**~~ — Closed 2026-05-04 via ceq#24, ceq#25. Migration Job lacked pod-level + container-level securityContext (Kyverno `restrict-capabilities` + `block-host-ports`) and the `ceq` namespace was missing the `enclii.dev/type: application` exemption label. Fixed both.
- ~~**🔴 Migration secret keys lowercase**~~ — Closed 2026-05-04 via ceq#27. Job used `database-url` / `redis-url` from `ceq-secrets`, but keys live there UPPERCASE (`DATABASE_URL`, `REDIS_URL`). studio-deployment uses `envFrom: secretRef` which is case-preserving so it worked; the migration Job using `secretKeyRef.key` did not. Migration now uses uppercase keys to match the rest of the manifest.
- ~~**🟠 ImagePullBackOff on private dash-form image**~~ — Closed 2026-05-04 via ceq#26. Migration Job didn't carry `imagePullSecrets: [ghcr-credentials]` so the GHCR pull returned 401. Studio + API deployments already had this; migration Job inherited the same secret.
- ~~**🟠 ceq.lol 502 after pods running**~~ — Closed 2026-05-04 via ceq#28. The `ceq` namespace had `default-deny-egress` + `default-deny-ingress` from the enclii onboarding bundle but no allow rules for cloudflared → ceq pods. Added 4 NPs: `allow-cloudflared-ingress` (ports 80, 5800, 5801, 8000), `allow-intra-namespace`, `allow-https-egress`, `allow-data-egress`. ceq.lol responded 200 within seconds.
- ~~**🟠 ArgoCD ceq-services Degraded — Service ports + worker SC**~~ — Closed 2026-05-04 via ceq#29. Live cluster ran `port: 80 → targetPort: 5800/5801` (manually patched during the cloudflared work) but source declared `port: 5800/5801`. ArgoCD's client-side-apply migration choked on `spec.ports[0].name: Required value`. Source aligned with live shape (`name: http, port: 80, targetPort: 5800/5801, protocol: TCP`). ceq-worker had no securityContext at all → Kyverno `restrict-capabilities` rejected every apply. Added pod-level `runAsNonRoot:true, runAsUser:1001, fsGroup:1001, seccompProfile`, container-level `privileged:false, allowPrivilegeEscalation:false, capabilities.drop:[ALL]`, explicit `ports: []`, and uppercase `REDIS_URL` (matches the migration Job pattern).
- **🟡 ceq Studio login — browser proof pending** — Janua OAuth client registered 2026-05-23 (`jnc_2EJwBz8xGVsGYOO2r3ck5CJH7YrQw4Yk`; authorize 302). The 2026-06-01 audit verified `app.ceq.lol` token exchange reaches Janua as an accepted client (`invalid_grant` for a bogus code), so the deployed Studio has an effective `JANUA_CLIENT_SECRET` via `ceq-janua-client-secret`. Real browser login with credentials and post-login smoke remain pending. Janua `GET /logout` returns 404 (P1, non-blocking for login). See `docs/JANUA_OPERATOR.md`.
- ~~**🔴 ceq.lol returning 502 cluster-wide for ~7 h**~~ — Closed 2026-05-04 ~08:00 UTC via ceq#31. The `kustomization.yaml` used legacy `commonLabels:` which propagated into `Service.spec.selector` AND `Deployment.spec.selector.matchLabels`, but pod template labels (carrying `app.kubernetes.io/name=ceq-studio` / `part-of=ceq`) overrode commonLabels at the pod level. Net: selector required 4 labels, pods only had 3 with conflicting values → endpoints empty → cloudflared got connection-refused → 502 across `ceq.lol` / `app.ceq.lol` / `api.ceq.lol` for ~7 hours after the prior session's apply triggered the mismatch. **Live mitigation**: kubectl patched the Service selectors to drop the 3 commonLabels keys (HTTP 200 returned within seconds). **Permanent fix**: switched to `labels: [{ includeSelectors: false, pairs: ... }]` so metadata labels still tag every resource for dashboards but selectors stay untouched. Pattern to avoid in other repos: any kustomization that mixes `commonLabels` with Deployment templates that already declare their own `app.kubernetes.io/name` / `part-of` will eventually mismatch.

---

*"The terminal awaits. Let's quantize some chaos."* — ceq.lol

<!-- END LEGACY_CLAUDE_IMPORT -->
