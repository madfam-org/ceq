"""Configuration management for ceq-api."""

import logging
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import AliasChoices, Field, RedisDsn, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        populate_by_name=True,
    )

    # Application
    app_name: str = "ceq-api"
    app_version: str = "0.1.0"
    environment: Literal["development", "staging", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"

    # Server
    host: str = "0.0.0.0"
    port: int = 5800
    workers: int = 1

    # Database — typed `str` rather than `PostgresDsn` so test runs can pass
    # `sqlite+aiosqlite://` (PostgresDsn rejects non-postgres schemes).
    # Production URL format is still validated at startup by the Validation
    # check below (see `errors.append(...)` block below).
    database_url: str = Field(
        default="postgresql+asyncpg://ceq:ceq_dev@localhost:5432/ceq_dev"
    )
    # Connection budget vs the SHARED postgres.data.svc: max_connections=100
    # for the ENTIRE cluster, ~90 in use at steady state, and a cluster-wide
    # exhaustion incident on 2026-07-22. Budget for ceq-api: 2 replicas x
    # (pool 5 + overflow 5) = 20 absolute max against a measured steady state
    # of ~8. Raise per-env via DATABASE_POOL_SIZE / DATABASE_MAX_OVERFLOW
    # (no env prefix configured), not by editing code. (Same pattern as
    # fortuna and janua.)
    # Set when the runtime routes through pgbouncer (transaction pooling):
    # migrations (ArgoCD PreSync job -> alembic) must keep a DIRECT postgres
    # connection. Unset => alembic uses database_url (direct deployments
    # unchanged).
    direct_database_url: str | None = Field(default=None)
    database_pool_size: int = Field(default=5)
    database_max_overflow: int = Field(default=5)

    # Redis (DB 14 per PORT_ALLOCATION.md)
    redis_url: RedisDsn = Field(default="redis://localhost:6379/14")

    # Furnace (GPU compute)
    furnace_api_url: str = "http://localhost:4210"
    furnace_api_key: str = ""

    # Janua (authentication)
    janua_api_url: str = Field(
        default="http://localhost:4100",
        validation_alias=AliasChoices("JANUA_API_URL", "JANUA_URL"),
    )
    janua_enabled: bool = True
    janua_jwks_url: str = Field(
        default="",
        validation_alias=AliasChoices("JANUA_JWKS_URL", "JANUA_PUBLIC_JWKS_URL"),
    )  # e.g. https://auth.madfam.io/.well-known/jwks.json
    janua_issuer: str = Field(
        default="",
        validation_alias=AliasChoices("JANUA_ISSUER", "JANUA_ISSUER_URL"),
    )  # e.g. https://auth.madfam.io
    janua_audience: str = Field(
        default="",
        validation_alias=AliasChoices("JANUA_AUDIENCE", "JANUA_AUDIENCE_ID"),
    )  # e.g. ceq-api

    # Janua service principals (client_credentials / machine-to-machine).
    #
    # Batch and machine callers cannot hold a browser session, so they mint a
    # short-lived RS256 token from Janua's `client_credentials` grant (ADR-006,
    # the same edge pattern as fashion-cabinet -> yantra4d). Those tokens carry
    # `token_use: "client_credentials"`, `sub: "service-account:<client_id>"`
    # (NOT a user UUID), `actor_type: "service_account"` and a `scope` string.
    #
    # A service token is accepted only when it carries `service_principal_scope`
    # AND its audience matches `janua_audience` (audience validation happens in
    # the normal JWKS decode). Set `service_principals_enabled=False` to hard-off
    # the whole path — human-user auth is unaffected either way.
    service_principals_enabled: bool = True
    service_principal_scope: str = Field(
        default="ceq:render",
        validation_alias=AliasChoices(
            "SERVICE_PRINCIPAL_SCOPE", "CEQ_SERVICE_PRINCIPAL_SCOPE"
        ),
    )

    # Worker job-lease API (`/v1/worker/*`).
    #
    # SEPARATE scope from `service_principal_scope` on purpose. `ceq:render` is
    # the *submit* capability handed to batch drivers (fashion-cabinet, the
    # studio's own machine client); `ceq:worker` is the *execute* capability
    # handed to GPU workers. They are different trust levels: a render client
    # holds someone's workload budget, a worker client holds every tenant's job
    # payloads. Splitting them means leaking a batch-driver secret cannot turn
    # into "read and complete arbitrary users' jobs", and a compromised Vast
    # instance cannot enqueue billable work. Neither scope implies the other —
    # `get_worker_principal` checks ONLY `worker_lease_scope`.
    worker_lease_enabled: bool = True
    worker_lease_scope: str = Field(
        default="ceq:worker",
        validation_alias=AliasChoices("WORKER_LEASE_SCOPE", "CEQ_WORKER_LEASE_SCOPE"),
    )
    # Visibility timeout: seconds a lease survives without a heartbeat before the
    # reaper returns the job to `ceq:jobs:pending`. Must exceed the worker's
    # heartbeat interval by a comfortable margin — a Vast instance doing a cold
    # model pull can stall well past a minute.
    worker_lease_ttl_seconds: int = Field(default=300, ge=10, le=3600)
    # Max wall-clock a single lease may be extended to across heartbeats. Bounds
    # a wedged-but-heartbeating worker so a job cannot be held forever.
    worker_lease_max_seconds: int = Field(default=3600, ge=60)
    # Delivery attempts before a failed job is dead-lettered instead of requeued.
    worker_lease_max_attempts: int = Field(default=3, ge=1, le=10)
    # Service principals executing jobs get their own limiter ceiling: a lease
    # poll loop is far chattier than a submit call.
    rate_limit_worker_lease: str = "600/minute"

    # Production submit API (`/v1/productions`, RFC 0061 Q7).
    #
    # A third scope, beside `ceq:render` and `ceq:worker`: the capability to
    # queue a production, a small graph of CPU jobs (capture, edit, export).
    # Holding it lets a client make CEQ's workers open web pages, so it is
    # granted to named clients only: the scope alone is not enough, the
    # client id must also be listed here. Both lists are empty by default, so
    # the route refuses every caller and every page until a deployment names
    # them. That is deliberate.
    production_submit_enabled: bool = True
    production_submit_scope: str = Field(
        default="ceq:produce",
        validation_alias=AliasChoices(
            "PRODUCTION_SUBMIT_SCOPE", "CEQ_PRODUCTION_SUBMIT_SCOPE"
        ),
    )
    # Janua client ids allowed to submit. JSON list in the environment.
    production_submit_client_ids: list[str] = []
    # Hosts a capture job may open, https only. An entry matches itself; an
    # entry starting with a dot matches any subdomain (".madfam.io"). RFC 0061
    # Q5: MADFAM's own public pages only.
    production_allowed_hosts: list[str] = []
    production_max_jobs: int = Field(default=20, ge=1, le=100)
    # Productions one client may have unfinished at a time.
    production_max_active_per_client: int = Field(default=10, ge=1)

    # Registry sync of tenant zero's brand kits (`POST /v1/brand-kits/sync`,
    # internal-devops RFC 0110, DL-4).
    #
    # A fourth scope, beside `ceq:render`, `ceq:worker` and `ceq:produce`: the
    # capability to write MADFAM's OWN brand kits from the registry's document.
    # It is the one machine write on the brand store, so four things must all
    # hold before a call is accepted, and each is closed by default:
    #   1. the switch is on (off here, so merging this deploys a route that
    #      answers 503);
    #   2. the token carries `brand_kit_sync_scope`. One colon on purpose:
    #      Janua reserves `ceq:<role>` for platform administrators to grant,
    #      and a scope with two colons is outside that reservation;
    #   3. the client id is listed in `brand_kit_sync_client_ids`;
    #   4. the token's organisation is `brand_kit_sync_tenant_org_id`, which
    #      is also the ONLY tenant the route writes to. It comes from this
    #      setting and never from the request.
    brand_kit_sync_enabled: bool = False
    brand_kit_sync_scope: str = Field(
        default="ceq:brand-kit-sync",
        validation_alias=AliasChoices(
            "BRAND_KIT_SYNC_SCOPE", "CEQ_BRAND_KIT_SYNC_SCOPE"
        ),
    )
    # Janua client ids allowed to sync. JSON list in the environment.
    brand_kit_sync_client_ids: list[str] = []
    # Tenant zero: the Janua organisation whose `Client` the sync writes to.
    brand_kit_sync_tenant_org_id: UUID | None = None

    # R2 Storage (Cloudflare)
    r2_endpoint: str = ""
    r2_access_key: str = ""
    r2_secret_key: str = ""
    r2_bucket: str = Field(
        default="ceq-assets",
        validation_alias=AliasChoices("R2_BUCKET", "R2_BUCKET_NAME"),
    )
    r2_public_url: str = ""

    # ComfyUI
    comfyui_default_timeout: int = 300  # 5 minutes
    comfyui_max_concurrent_jobs: int = 10
    max_active_jobs_per_user: int = 5
    max_active_jobs_pro: int = 10
    max_active_jobs_studio: int = 25
    max_active_jobs_admin: int = 0

    # Commercial metering
    render_credit_debits_enabled: bool = False
    render_credit_cost_card: int = 5
    render_credit_cost_audio: int = 3
    render_credit_cost_3d: int = 10
    gpu_job_credit_debits_enabled: bool = False
    gpu_job_credit_cost_image: int = 25
    gpu_job_credit_cost_video: int = 75
    gpu_job_credit_cost_3d: int = 50
    gpu_job_credit_cost_default: int = 25
    # Same flag as GPU jobs (`gpu_job_credit_debits_enabled`): a vectorize job
    # is debited when accepted and refunded once if it fails or is cancelled.
    # The price is the owner's to set; this default only mirrors an image job.
    gpu_job_credit_cost_vectorize: int = 25

    # Vectorize (Unlimited-SVG, image -> SVG). Off until a worker that leases
    # the `vectorize` kind is running: with no such worker a job would wait on
    # its list forever, so the route answers 503 instead of accepting it.
    vectorize_enabled: bool = False
    # The model every worker must be running. A job carries this revision and a
    # worker whose own pin differs refuses it, so a reused result always names
    # the weights that produced it. Change it together with the worker's pin.
    vectorize_model_id: str = "baidu/Unlimited-SVG"
    vectorize_model_revision: str = "b639846504cd82058351bd2db65da17c4a848b6c"
    vectorize_max_upload_mb: int = Field(default=20, ge=1, le=100)
    # Longest side and total pixels an uploaded image may have. The worker pads
    # every image to 2048 x 2048, so more pixels add nothing but decode time.
    vectorize_max_side_px: int = Field(default=8192, ge=64, le=16384)
    vectorize_max_pixels: int = Field(default=40_000_000, ge=4096)
    vectorize_min_side_px: int = Field(default=16, ge=1)
    # Tokens a job may ask the model to write. A complex image needs over
    # 10,000; on a CPU each one costs real time, so the default is lower than
    # the ceiling and a caller raises it per job.
    vectorize_default_max_new_tokens: int = Field(default=12000, ge=256, le=30000)
    vectorize_max_new_tokens: int = Field(default=30000, ge=256, le=30000)
    # How long an identical request (same image bytes, same settings, same
    # caller, temperature 0) is answered with the earlier job instead of a new
    # run. Greedy decoding gives the same SVG, so a re-run is pure cost.
    vectorize_reuse_ttl_seconds: int = Field(default=30 * 24 * 3600, ge=0)

    # Rate Limiting
    rate_limit_enabled: bool = True
    rate_limit_default: str = "100/minute"
    rate_limit_uploads: str = "10/minute"
    rate_limit_jobs: str = "30/minute"
    # Service principals get their OWN limiter bucket, keyed by client_id, so a
    # 720-object backfill cannot starve human users out of the shared default
    # bucket. The global per-identity default (100/minute) still applies on top;
    # this is the ceiling for the service identity specifically.
    rate_limit_service_principal: str = "100/minute"

    # Security
    max_request_size_mb: int = 1  # Default max request size
    max_upload_size_mb: int = 100  # Max upload size for assets
    presigned_url_expiry_seconds: int = 3600  # 1 hour

    # Worker callback channel
    job_completion_callback_token: str = ""
    job_completion_callback_path: str = "/v1/jobs/{job_id}/outputs/report"
    job_completion_callback_timeout_seconds: float = 5.0
    job_completion_dead_letter_key: str = "ceq:jobs:completion:dead"

    # User job completion webhooks
    job_webhook_secret: str = ""
    job_webhook_timeout_seconds: float = 5.0
    job_webhook_max_attempts: int = 3
    job_webhook_retry_backoff_seconds: float = 1.0

    # CORS
    cors_origins: list[str] = [
        "http://localhost:5800",
        "http://localhost:5801",
        "https://ceq.lol",
        "https://app.ceq.lol",
    ]

    # InterestGate / pre-monetization feature-interest capture
    # When `interest_enabled=True` (default), the public POST /v1/interest/
    # endpoint accepts email + feature_key submissions from the studio's
    # InterestGate component. Set to False to hard-disable capture (the
    # endpoint will return 503).
    interest_enabled: bool = True

    # Public landing demo — rate-limited /v1/demo/* renders without auth/credits.
    demo_enabled: bool = True

    # Outbound webhook to Phynd-CRM. When CRM_WEBHOOK_URL is empty the
    # `dispatch_interest_to_crm` background task is a no-op — the row is still
    # persisted, we just skip the push. Set both values to wire CRM sync.
    crm_webhook_url: str = ""
    crm_webhook_secret: str = ""
    crm_webhook_timeout_seconds: float = 5.0

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        """Validate required settings for production environment."""
        if self.environment == "production":
            errors = []

            # R2 Storage validation
            if not self.r2_endpoint:
                errors.append("R2_ENDPOINT is required in production")
            if not self.r2_access_key:
                errors.append("R2_ACCESS_KEY is required in production")
            if not self.r2_secret_key:
                errors.append("R2_SECRET_KEY is required in production")

            # Janua validation
            if self.janua_enabled and "localhost" in self.janua_api_url:
                errors.append("JANUA_API_URL cannot be localhost in production")

            if not self.job_completion_callback_token:
                errors.append(
                    "JOB_COMPLETION_CALLBACK_TOKEN is required in production"
                )

            # Database validation
            db_url = str(self.database_url)
            if "localhost" in db_url or "ceq_dev" in db_url:
                errors.append("DATABASE_URL appears to be a development URL")

            # Structural validation — the URL must actually be a URL.
            #
            # DATABASE_URL is not authored by hand: it is rendered by a Go
            # template in the ExternalSecret (infrastructure/k8s/
            # external-secret.yaml). A template bug can therefore hand us a
            # syntactically valid *string* that is not a usable DSN at all.
            # That is not hypothetical: between 2026-08-24 (#73) and
            # 2026-09-09 a mis-ordered `regexReplaceAll` rendered the whole
            # value as the bare fragment `@pgbouncer.data.svc.cluster.local:6432`
            # — no scheme, no credentials, no database — and every ceq-api pod
            # crash-looped inside `create_async_engine` with
            # `sqlalchemy.exc.ArgumentError: Could not parse SQLAlchemy URL`,
            # a traceback that names neither DATABASE_URL nor the template.
            #
            # Failing here instead turns a 20-frame SQLAlchemy stack into one
            # line that names the variable and the rendering layer, so the next
            # occurrence is diagnosable from `kubectl logs` alone.
            parsed_db = urlsplit(db_url)
            if not parsed_db.scheme or not parsed_db.hostname:
                errors.append(
                    "DATABASE_URL is not a parseable database URL "
                    f"(scheme={parsed_db.scheme or '<missing>'}, "
                    f"host={parsed_db.hostname or '<missing>'}). "
                    "It is rendered by the ExternalSecret Go template in "
                    "infrastructure/k8s/external-secret.yaml — check that "
                    "template's output, not Vault."
                )

            if errors:
                error_msg = "Production configuration errors:\n" + "\n".join(f"  - {e}" for e in errors)
                raise ValueError(error_msg)

        elif self.environment == "staging" and not self.r2_endpoint:
            # Warnings for staging
            logger.warning("R2_ENDPOINT not configured - storage features will be disabled")

        return self

    @property
    def is_production(self) -> bool:
        """Check if running in production mode."""
        return self.environment == "production"

    @property
    def r2_configured(self) -> bool:
        """Check if R2 storage is configured."""
        return bool(self.r2_endpoint and self.r2_access_key and self.r2_secret_key)


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
