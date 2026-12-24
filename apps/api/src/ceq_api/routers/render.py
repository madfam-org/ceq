"""
/v1/render — generic asset generation.

Deterministic, cached renders. Given a template + data, return a stable public
URL. Identical inputs hit the R2 cache and skip re-rendering.

Three asset families today:
  - image: /v1/render/card, /v1/render/thumbnail  (Pillow-based)
           /v1/render/link-preview-card           (SVG composed, rasterised by resvg; keeps a record)
  - audio: /v1/render/audio                       (stdlib WAV synthesis)
  - 3D:    /v1/render/3d                          (stdlib GLB writer)

All three flow through a single generic dispatcher (`_render_asset`) — they
differ only in which templates they accept. The cache, hash, and response
shape are uniform across families.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ceq_api.auth import JanuaUser, get_service_or_user
from ceq_api.config import get_settings
from ceq_api.credit_ledger import debit_credits, require_credit_balance
from ceq_api.db import get_db
from ceq_api.render import RenderCache, registry, render_hash
from ceq_api.render.records import RenderRecords
from ceq_api.storage import StorageClient, get_storage

logger = logging.getLogger(__name__)
settings = get_settings()

router = APIRouter()


# ---------- schemas ----------


class RenderRequest(BaseModel):
    """Generic render request."""

    template: str = Field(..., description="Template identifier (e.g. 'card-standard').")
    data: dict[str, Any] = Field(..., description="Template-specific input.")


class RenderResponse(BaseModel):
    """Render response — identical shape for cache hit and miss."""

    url: str = Field(..., description="Public URL for the rendered asset.")
    storage_uri: str = Field(..., description="Internal R2 URI (r2://bucket/key).")
    hash: str = Field(..., description="Deterministic input hash.")
    template: str
    template_version: str
    content_type: str
    cached: bool = Field(..., description="True if served from R2 cache.")


# ---------- image render (cards) ----------


@router.post(
    "/card",
    response_model=RenderResponse,
    summary="Render a card thumbnail",
    description=(
        "Render a card-shaped thumbnail from structured data. Deterministic: "
        "identical inputs return the same cached URL. Safe to call on every "
        "record save — cache lookups are cheap."
    ),
)
async def render_card(
    request: RenderRequest,
    user: Annotated[JanuaUser, Depends(get_service_or_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageClient, Depends(get_storage)],
) -> RenderResponse:
    return await _render_asset(
        template=request.template or "card-standard",
        data=request.data,
        render_family="card",
        user=user,
        db=db,
        storage=storage,
    )


@router.post(
    "/thumbnail",
    response_model=RenderResponse,
    summary="Render a thumbnail (generic)",
    description=(
        "Generic thumbnail endpoint. Template name is required — callers opt "
        "into a specific visual style via `template`. See GET /v1/render/templates."
    ),
)
async def render_thumbnail(
    request: RenderRequest,
    user: Annotated[JanuaUser, Depends(get_service_or_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageClient, Depends(get_storage)],
) -> RenderResponse:
    return await _render_asset(
        template=request.template,
        data=request.data,
        render_family="card",
        user=user,
        db=db,
        storage=storage,
    )


class TemplateInfo(BaseModel):
    name: str
    version: str
    content_type: str
    extension: str


@router.get(
    "/templates",
    response_model=list[TemplateInfo],
    summary="List available render templates",
)
async def list_templates(
    user: Annotated[JanuaUser, Depends(get_service_or_user)],
) -> list[TemplateInfo]:
    return [
        TemplateInfo(
            name=name,
            version=registry.get(name).version,
            content_type=registry.get(name).content_type,
            extension=registry.get(name).extension,
        )
        for name in registry.names()
    ]


# ---------- audio render ----------


@router.post(
    "/audio",
    response_model=RenderResponse,
    summary="Render an audio asset",
    description=(
        "Render a deterministic audio asset (WAV). Current templates: "
        "`tone-beep` (parametric sine-wave beep with ADSR envelopes — useful "
        "for notification chimes and UI feedback sounds). Deterministic, "
        "cached, same response shape as /card and /thumbnail."
    ),
)
async def render_audio(
    request: RenderRequest,
    user: Annotated[JanuaUser, Depends(get_service_or_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageClient, Depends(get_storage)],
) -> RenderResponse:
    return await _render_asset(
        template=request.template or "tone-beep",
        data=request.data,
        render_family="audio",
        user=user,
        db=db,
        storage=storage,
    )


# ---------- 3D render ----------


@router.post(
    "/3d",
    response_model=RenderResponse,
    summary="Render a 3D asset",
    description=(
        "Render a deterministic 3D asset (GLB / glTF 2.0 binary). Current "
        "templates: `card-plate` (parametric rounded-rectangle plate — 3D "
        "counterpart to card-standard, useful as a physical-prototype preview "
        "or AR card holder). Deterministic, cached, same response shape as "
        "/card and /thumbnail."
    ),
)
async def render_3d(
    request: RenderRequest,
    user: Annotated[JanuaUser, Depends(get_service_or_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageClient, Depends(get_storage)],
) -> RenderResponse:
    return await _render_asset(
        template=request.template or "card-plate",
        data=request.data,
        render_family="3d",
        user=user,
        db=db,
        storage=storage,
    )


# ---------- link-preview cards (rendered and recorded) ----------

LINK_PREVIEW_TEMPLATE = "link-preview-card"


class RecordedRenderRequest(BaseModel):
    """A render that is kept on record under the caller's tenant."""

    subject: str = Field(
        ...,
        description="The caller's name for what is rendered, as a slug (a card's: 'nauta', 'janua-docs').",
    )
    data: dict[str, Any] = Field(..., description="Template-specific input.")
    source: str | None = Field(
        None,
        max_length=300,
        description="Where the data came from, for the record (a repository, a path and a commit).",
    )


class RenderRecordInfo(BaseModel):
    """What the record of a render says."""

    tenant: str
    subject: str
    record_uri: str = Field(..., description="Internal R2 URI of the record (r2://bucket/key).")
    data_sha256: str
    object_sha256: str
    object_bytes: int
    rendered_at: str
    rendered_by: str
    source: str | None
    current_since: str = Field(..., description="When this render became the subject's current one.")


class RecordedRenderResponse(RenderResponse):
    record: RenderRecordInfo


class RecordedSubject(BaseModel):
    subject: str
    hash: str | None = Field(..., description="The hash of the subject's current render.")
    url: str | None
    storage_uri: str | None
    object_sha256: str | None
    template_version: str | None
    up_to_date: bool = Field(
        ...,
        description="True when the current render was made by the template version registered now.",
    )
    rendered_at: str | None
    current_since: str | None
    source: str | None
    superseded: list[str] = Field(..., description="Hashes of this subject's earlier renders, still on record.")


class RecordedSubjects(BaseModel):
    tenant: str
    template: str
    template_version: str
    subjects: list[RecordedSubject]


def _tenant(user: JanuaUser) -> str:
    """The tenant a record belongs to: the caller's organization, from the token and never from the request."""
    return str(user.org_id) if user.org_id else f"principal-{user.id}"


@router.post(
    "/link-preview-card",
    response_model=RecordedRenderResponse,
    summary="Render a link-preview card and keep its record",
    description=(
        "Render the 1200x630 picture drawn when a link is pasted (template "
        "`link-preview-card`) and keep a content-addressed record of the render "
        "under the caller's tenant: what it was made from, by which template "
        "version, when, and where the object is. Identical inputs return the "
        "same object and the same record."
    ),
)
async def render_link_preview_card(
    request: RecordedRenderRequest,
    user: Annotated[JanuaUser, Depends(get_service_or_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageClient, Depends(get_storage)],
) -> RecordedRenderResponse:
    records = RenderRecords(storage)
    tenant = _tenant(user)
    try:
        records.record_key(tenant, LINK_PREVIEW_TEMPLATE, request.subject, "0")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    captured: list[bytes] = []
    rendered = await _render_asset(
        template=LINK_PREVIEW_TEMPLATE,
        data=request.data,
        render_family="card",
        user=user,
        db=db,
        storage=storage,
        captured=captured,
    )
    renderer = registry.get(LINK_PREVIEW_TEMPLATE)
    try:
        record = await records.get(tenant, LINK_PREVIEW_TEMPLATE, request.subject, rendered.hash)
        if record is None:
            # The object may be in the cache from a render that kept no record. The same input gives the same
            # bytes, so rendering again is how the record learns the object's checksum without reading it back.
            try:
                asset_bytes = captured[0] if captured else renderer.render(request.data)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
                ) from exc
            made_with = {"typefaces": renderer.typefaces(request.data)}  # type: ignore[attr-defined]
            record = await records.write(
                tenant=tenant,
                template=LINK_PREVIEW_TEMPLATE,
                template_version=renderer.version,
                subject=request.subject,
                digest=rendered.hash,
                data=request.data,
                storage_uri=rendered.storage_uri,
                content_type=renderer.content_type,
                rendered=asset_bytes,
                rendered_by=user.principal_key,
                source=request.source,
                made_with=made_with,
            )
        pointer = await records.set_current(record, set_by=user.principal_key)
    except HTTPException:
        raise
    except Exception:
        logger.exception("render record write failed for subject=%s hash=%s", request.subject, rendered.hash)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="render failed: record write error",
        ) from None

    return RecordedRenderResponse(
        **rendered.model_dump(),
        record=RenderRecordInfo(
            tenant=tenant,
            subject=request.subject,
            record_uri=storage.storage_uri_for(
                records.record_key(tenant, LINK_PREVIEW_TEMPLATE, request.subject, rendered.hash)
            ),
            data_sha256=record["data_sha256"],
            object_sha256=record["object"]["sha256"],
            object_bytes=record["object"]["bytes"],
            rendered_at=record["rendered_at"],
            rendered_by=record["rendered_by"],
            source=record.get("source"),
            current_since=pointer["set_at"],
        ),
    )


@router.get(
    "/link-preview-cards",
    response_model=RecordedSubjects,
    summary="List the caller's tenant's link-preview cards",
    description=(
        "Every card this tenant has on record: the hash and address of its "
        "current render, whether that render was made by the template version "
        "registered now, and the hashes of its earlier renders."
    ),
)
async def list_link_preview_cards(
    user: Annotated[JanuaUser, Depends(get_service_or_user)],
    storage: Annotated[StorageClient, Depends(get_storage)],
) -> RecordedSubjects:
    if not storage.is_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="render records unavailable: R2 storage not configured",
        )
    tenant = _tenant(user)
    live = registry.get(LINK_PREVIEW_TEMPLATE).version
    try:
        rows = await RenderRecords(storage).list(tenant, LINK_PREVIEW_TEMPLATE)
    except Exception:
        logger.exception("render record list failed for tenant=%s", tenant)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="render records unavailable: storage read error",
        ) from None
    subjects = []
    for row in rows:
        pointer = row["current"] or {}
        uri = pointer.get("storage_uri")
        subjects.append(
            RecordedSubject(
                subject=row["subject"],
                hash=pointer.get("hash"),
                url=storage.get_public_url(uri) if uri else None,
                storage_uri=uri,
                object_sha256=pointer.get("object_sha256"),
                template_version=pointer.get("template_version"),
                up_to_date=pointer.get("template_version") == live,
                rendered_at=pointer.get("rendered_at"),
                current_since=pointer.get("set_at"),
                source=pointer.get("source"),
                superseded=row["superseded"],
            )
        )
    return RecordedSubjects(
        tenant=tenant, template=LINK_PREVIEW_TEMPLATE, template_version=live, subjects=subjects
    )


# ---------- internal ----------


async def _render_asset(
    template: str,
    data: dict[str, Any],
    render_family: str,
    user: JanuaUser,
    db: AsyncSession,
    storage: StorageClient,
    *,
    skip_credits: bool = False,
    captured: list[bytes] | None = None,
) -> RenderResponse:
    """
    Generic render dispatcher. Works for any registered renderer regardless
    of output media — image/png, audio/wav, model/gltf-binary all flow through
    the same hash + cache + response pipeline.

    `captured`, when given, receives the rendered bytes on a cache miss, for a
    caller that keeps a record of the render. It stays empty on a cache hit.
    """
    try:
        renderer = registry.get(template)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"unknown template: {template!r}",
        ) from None

    if not storage.is_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="render cache unavailable: R2 storage not configured",
        )

    digest = render_hash(template, data, renderer.version)
    cache = RenderCache(storage)
    key = cache.key(template, digest, renderer.extension)
    storage_uri = storage.storage_uri_for(key)

    cached = await cache.exists(key)
    if not cached:
        credit_cost = _render_credit_cost(render_family)
        credit_idempotency_key = _render_credit_idempotency_key(
            user_id=str(user.id),
            template=template,
            digest=digest,
        )
        if not skip_credits and settings.render_credit_debits_enabled:
            await require_credit_balance(
                db,
                user_id=user.id,
                amount=credit_cost,
                idempotency_key=credit_idempotency_key,
            )

        try:
            asset_bytes = renderer.render(data)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except Exception:
            logger.exception("render failed for template=%s digest=%s", template, digest)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="render failed",
            ) from None

        try:
            await cache.put(key=key, body=asset_bytes, content_type=renderer.content_type)
        except Exception:
            logger.exception("render cache write failed for key=%s", key)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="render failed: cache write error",
            ) from None
        if captured is not None:
            captured.append(asset_bytes)

        if not skip_credits and settings.render_credit_debits_enabled:
            await debit_credits(
                db,
                user_id=user.id,
                org_id=user.org_id,
                amount=credit_cost,
                reason=f"render:{render_family}:{template}",
                idempotency_key=credit_idempotency_key,
                metadata={
                    "render_family": render_family,
                    "template": template,
                    "template_version": renderer.version,
                    "hash": digest,
                    "storage_uri": storage_uri,
                    "content_type": renderer.content_type,
                },
            )

    public_url = storage.get_public_url(storage_uri)
    return RenderResponse(
        url=public_url,
        storage_uri=storage_uri,
        hash=digest,
        template=template,
        template_version=renderer.version,
        content_type=renderer.content_type,
        cached=cached,
    )


def _render_credit_cost(render_family: str) -> int:
    if render_family == "audio":
        return settings.render_credit_cost_audio
    if render_family == "3d":
        return settings.render_credit_cost_3d
    return settings.render_credit_cost_card


def _render_credit_idempotency_key(
    *,
    user_id: str,
    template: str,
    digest: str,
) -> str:
    return f"render:{user_id}:{template}:{digest}"
