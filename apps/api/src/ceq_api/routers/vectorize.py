"""/v1/vectorize: redraw one image as an editable SVG (Unlimited-SVG).

``POST /v1/vectorize`` takes one PNG, JPEG or WebP upload, stores it once under
its own digest, and queues a ``vectorize`` job. The result arrives the way every
job's does: ``GET /v1/jobs/{id}`` (or its WebSocket stream) until the job is
``completed``, then its single output, an ``image/svg+xml`` file.

The route is off (503) until ``VECTORIZE_ENABLED`` is set, which an operator
does once a worker that leases the ``vectorize`` kind is running: without one,
an accepted job would wait on its list forever.

An identical request from the same caller (same image bytes, same settings,
temperature 0) is answered with the earlier job instead of a new run: greedy
decoding writes the same SVG again, and on a CPU a run costs minutes.
See ``ceq_api.vectorize`` for the contract and ``docs/VECTORIZE.md`` for the
whole feature.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ceq_api.auth import JanuaUser, get_service_or_user
from ceq_api.config import get_settings
from ceq_api.db import get_db
from ceq_api.db.redis import enqueue_job, get_redis
from ceq_api.job_billing import debit_gpu_job_credits, refund_gpu_job_credits
from ceq_api.job_kinds import JobKind
from ceq_api.models import Job
from ceq_api.models.job import JobStatus
from ceq_api.quotas import active_job_limit_for_user, require_active_job_quota
from ceq_api.storage import StorageClient, get_storage
from ceq_api.vectorize import (
    PREPROCESS,
    VectorizeInputError,
    input_key,
    inspect_image,
    reuse_digest,
    reuse_key,
)

logger = logging.getLogger(__name__)
settings = get_settings()

router = APIRouter()

# Job states an earlier run may be in and still be handed back for a repeat.
REUSABLE = frozenset({JobStatus.QUEUED.value, JobStatus.RUNNING.value, JobStatus.COMPLETED.value})


class VectorizeInfo(BaseModel):
    """Whether the route accepts work, and what it runs."""

    enabled: bool
    model_id: str
    model_revision: str
    preprocess: str
    formats: list[str]
    max_upload_bytes: int
    max_side_px: int
    max_pixels: int
    default_max_new_tokens: int
    max_new_tokens: int


class VectorizeAccepted(BaseModel):
    """The job that will write the SVG, new or reused."""

    job_id: UUID
    status: str = Field(description="queued | running | completed")
    reused: bool = Field(
        description="True when an identical earlier request's job is returned instead of a new run"
    )
    poll_url: str = Field(description="GET this for status; the SVG is the job's output")
    model_id: str
    model_revision: str
    source_sha256: str
    message: str


def _info() -> VectorizeInfo:
    return VectorizeInfo(
        enabled=settings.vectorize_enabled,
        model_id=settings.vectorize_model_id,
        model_revision=settings.vectorize_model_revision,
        preprocess=PREPROCESS,
        formats=["image/png", "image/jpeg", "image/webp"],
        max_upload_bytes=settings.vectorize_max_upload_mb * 1024 * 1024,
        max_side_px=settings.vectorize_max_side_px,
        max_pixels=settings.vectorize_max_pixels,
        default_max_new_tokens=settings.vectorize_default_max_new_tokens,
        max_new_tokens=settings.vectorize_max_new_tokens,
    )


@router.get("/info", response_model=VectorizeInfo, summary="What /v1/vectorize accepts")
async def vectorize_info(
    _user: Annotated[JanuaUser, Depends(get_service_or_user)],
) -> VectorizeInfo:
    return _info()


@router.post(
    "",
    response_model=VectorizeAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue an image to be redrawn as SVG",
    responses={
        200: {"description": "An identical earlier request's job, returned instead of a new run"},
        413: {"description": "The upload is over the size limit"},
        415: {"description": "Not a PNG, JPEG or WebP image"},
        422: {"description": "The image or a parameter is out of bounds"},
        503: {"description": "Vectorize is switched off, or storage or the queue is unavailable"},
    },
)
async def submit_vectorize(
    response: Response,
    file: Annotated[UploadFile, File(description="PNG, JPEG or WebP; one frame")],
    user: Annotated[JanuaUser, Depends(get_service_or_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageClient, Depends(get_storage)],
    redis: Annotated[Any, Depends(get_redis)],
    temperature: Annotated[
        float,
        Form(
            ge=0.0,
            le=1.0,
            description=(
                "0 (default) is greedy and repeatable: drawings, logos, diagrams, text. "
                "0.5-0.8 suits photos, where greedy decoding can loop."
            ),
        ),
    ] = 0.0,
    max_new_tokens: Annotated[
        int | None,
        Form(ge=256, le=30000, description="Longest SVG the model may write, in tokens"),
    ] = None,
) -> VectorizeAccepted:
    if not settings.vectorize_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Vectorize is not switched on in this deployment yet.",
        )
    tokens = max_new_tokens or settings.vectorize_default_max_new_tokens
    if tokens > settings.vectorize_max_new_tokens:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"max_new_tokens may be at most {settings.vectorize_max_new_tokens}.",
        )

    limit = settings.vectorize_max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"The upload is over {settings.vectorize_max_upload_mb} MB.",
        )
    try:
        facts = inspect_image(data, settings)
    except VectorizeInputError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None

    if not getattr(storage, "is_configured", False):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Object storage is not configured on this deployment.",
        )

    key = input_key(facts)
    source_uri = f"r2://{settings.r2_bucket}/{key}"
    params: dict[str, Any] = {
        "model_id": settings.vectorize_model_id,
        "model_revision": settings.vectorize_model_revision,
        "preprocess": PREPROCESS,
        "source_uri": source_uri,
        "source_sha256": facts.sha256,
        "source_content_type": facts.content_type,
        "source_width": facts.width,
        "source_height": facts.height,
        "temperature": float(temperature),
        "max_new_tokens": tokens,
    }

    remembered = None
    if params["temperature"] == 0.0 and settings.vectorize_reuse_ttl_seconds > 0:
        remembered = reuse_key(user.principal_key, reuse_digest(params))
        earlier = await _reusable_job(db, redis, remembered, user)
        if earlier is not None:
            response.status_code = status.HTTP_200_OK
            return _accepted(earlier, facts.sha256, reused=True)

    await require_active_job_quota(
        db,
        user_id=user.id,
        max_active_jobs=active_job_limit_for_user(user, settings),
    )

    # Stored once per distinct image, whoever sends it. Not public: the worker
    # reads it through a short presigned URL.
    if not await storage.head_object(key):
        await storage.put_object(
            key=key,
            body=data,
            content_type=facts.content_type,
            cache_control="private, no-store",
        )

    job = Job(
        kind=JobKind.VECTORIZE.value,
        workflow_id=None,
        user_id=user.id,
        status=JobStatus.QUEUED.value,
        input_params=params,
        queued_at=datetime.now(UTC),
    )
    db.add(job)
    await db.flush()
    await db.refresh(job)
    await debit_gpu_job_credits(db, settings, job, user, category="vectorize")
    # The row is committed before the job is queued: a worker that leases it at
    # once must find it.
    await db.commit()

    payload = {
        "id": str(job.id),
        "kind": JobKind.VECTORIZE.value,
        "input": {"params": params, "job_id": str(job.id)},
    }
    try:
        await enqueue_job(payload, client=redis)
    except Exception as exc:  # noqa: BLE001 - any queue failure leaves an orphan row
        logger.error("Vectorize job %s could not be queued: %s", job.id, exc)
        job.status = JobStatus.FAILED.value
        job.error = "The job could not be queued."
        job.completed_at = datetime.now(UTC)
        await refund_gpu_job_credits(db, settings, job, reason="enqueue_failed")
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The job queue is unavailable; nothing was charged. Try again.",
        ) from None

    if remembered is not None:
        try:
            await redis.set(remembered, str(job.id), ex=settings.vectorize_reuse_ttl_seconds)
        except Exception as exc:  # noqa: BLE001 - reuse is an optimization only
            logger.warning("Vectorize job %s: reuse key not stored: %s", job.id, exc)

    logger.info(
        "Vectorize job %s queued for %s (%sx%s %s, %s bytes, temperature %s, %s tokens)",
        job.id,
        user.principal_key,
        facts.width,
        facts.height,
        facts.format,
        facts.size_bytes,
        params["temperature"],
        tokens,
    )
    return _accepted(job, facts.sha256, reused=False)


async def _reusable_job(
    db: AsyncSession, redis: Any, key: str, user: JanuaUser
) -> Job | None:
    """The earlier job for this exact request, if it can still be handed back."""
    try:
        raw = await redis.get(key)
    except Exception as exc:  # noqa: BLE001 - without the hint, run the job again
        logger.warning("Vectorize reuse lookup failed: %s", exc)
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if not isinstance(raw, str):
        return None
    try:
        job_id = UUID(raw)
    except ValueError:
        return None
    job = await db.get(Job, job_id)
    if (
        job is None
        or job.user_id != user.id
        or job.kind != JobKind.VECTORIZE.value
        or job.status not in REUSABLE
    ):
        return None
    return job


def _accepted(job: Job, source_sha256: str, *, reused: bool) -> VectorizeAccepted:
    params = job.input_params or {}
    return VectorizeAccepted(
        job_id=job.id,
        status=job.status,
        reused=reused,
        poll_url=f"/v1/jobs/{job.id}",
        model_id=str(params.get("model_id", settings.vectorize_model_id)),
        model_revision=str(params.get("model_revision", settings.vectorize_model_revision)),
        source_sha256=source_sha256,
        message=(
            "Signal already acquired: the same image was vectorized before."
            if reused
            else "Tracing the latent outline... queued."
        ),
    )
