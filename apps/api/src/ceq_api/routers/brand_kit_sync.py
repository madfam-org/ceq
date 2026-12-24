"""``POST /v1/brand-kits/sync`` — the registry writes tenant zero's own kits.

The one machine write on the brand store, and the one exception to «kit
management is a person with a tenant». MADFAM keeps its own brands and its
design language in its registry (internal-devops, RFC 0110, DL-1); ceq's kits
for tenant zero are a copy of it, and this route is what copies. A client's
brand book is not touched by any of this: it stays a person's to manage through
the tenant routes.

What holds here
---------------
- **One tenant, from configuration.** The ``Client`` written to is the one bound
  to ``BRAND_KIT_SYNC_TENANT_ORG_ID``. Nothing in the request names a tenant,
  and the token cannot either: its organisation is only checked against the same
  setting. No other tenant's row is read for its content or written at all.
- **It onboards nobody.** If tenant zero has no ``Client`` row the answer is a
  404 that says so. Binding an organisation stays ``POST /v1/brand-kits/clients``.
- **Only its own kits.** A kit this route wrote carries
  ``guidelines.sync.managed_by``. It updates and deactivates those and no other;
  a kit a person made under a name the registry wants is a 409 for the whole
  document, and nothing is written.
- **Soft, like PATCH.** A changed kit is updated in place and its ``version``
  goes up by one. A kit the document no longer lists, or now refuses, is
  deactivated, never deleted. A superseded mark's asset is deactivated and its
  bytes kept.
- **The same document twice changes nothing.** No ``version`` moves, no row is
  written, no file is uploaded. A later document with the same content moves
  only ``guidelines.sync.registry.checked_commit``, and no ``version``.
- **No PUT, no DELETE.** It is a POST; the route-tree test still holds.
"""

import logging
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ceq_api.auth import JanuaUser, get_brand_kit_sync_principal
from ceq_api.brand_kit_sync import (
    MANAGED_BY,
    SCHEMA,
    DesiredKit,
    DesiredLogo,
    SyncDocument,
    desired_brand,
    desired_house,
    provenance,
    refusals_for_brand,
    refusals_for_house,
    slug,
)
from ceq_api.config import get_settings
from ceq_api.db import get_db
from ceq_api.models import BrandAsset, BrandKit, Client
from ceq_api.storage import StorageClient, get_storage

logger = logging.getLogger(__name__)

router = APIRouter()

#: The tag on an asset this route uploaded. It deactivates only assets that carry it.
SYNC_TAG = "registry-sync"

Outcome = Literal["created", "updated", "unchanged", "refused", "deactivated"]


class KitOutcome(BaseModel):
    key: str
    name: str
    outcome: Outcome
    kit_id: UUID | None = None
    version: int | None = None
    #: Why a kit was refused (the codes of ``ceq_api.brand_kit_sync``), or
    #: ``not_listed`` for a kit the document no longer names.
    reasons: list[str] = []
    #: A refused kit that existed and was switched off by this call.
    deactivated: bool = False


class SyncResult(BaseModel):
    schema_version: str = SCHEMA
    dry_run: bool
    client_slug: str
    registry_commit: str
    kits: list[KitOutcome]
    counts: dict[str, int]


# === Reading what is there =================================================


def _sync_block(kit: BrandKit) -> dict[str, Any] | None:
    block = (kit.guidelines or {}).get("sync")
    if isinstance(block, dict) and block.get("managed_by") == MANAGED_BY:
        return block
    return None


def _wanted_guidelines(want: DesiredKit) -> dict[str, Any]:
    """A kit's guidelines as the registry wants them, without the provenance stamp."""
    return {
        **want.guidelines,
        "sync": {"managed_by": MANAGED_BY, "schema": SCHEMA, "key": want.key, "kind": want.kind},
    }


def _stored_guidelines(kit: BrandKit) -> dict[str, Any]:
    stored = dict(kit.guidelines or {})
    if isinstance(stored.get("sync"), dict):
        stored["sync"] = {k: v for k, v in stored["sync"].items() if k != "registry"}
    return stored


def _asset_for(logo: DesiredLogo, kit: BrandKit, assets: list[BrandAsset]) -> BrandAsset | None:
    """The live asset of this kit that already holds the mark's exact bytes."""
    for asset in assets:
        if (
            asset.brand_kit_id == kit.id
            and asset.is_active
            and asset.kind == logo.kind
            and asset.checksum == logo.mark.sha256
        ):
            return asset
    return None


def _logos_as_wanted(want: DesiredKit, kit: BrandKit, assets: list[BrandAsset]) -> bool:
    if want.logo is None:
        return not kit.logos
    asset = _asset_for(want.logo, kit, assets)
    return asset is not None and dict(kit.logos or {}) == {want.logo.variant: str(asset.id)}


def _content_as_wanted(want: DesiredKit, kit: BrandKit, assets: list[BrandAsset]) -> bool:
    return (
        kit.is_active
        and kit.name == want.name
        and kit.description == want.description
        and dict(kit.palette or {}) == want.palette
        and dict(kit.typography or {}) == want.typography
        and _stored_guidelines(kit) == _wanted_guidelines(want)
        and _logos_as_wanted(want, kit, assets)
    )


# === Writing ===============================================================


def _retire_sync_logos(kit: BrandKit, assets: list[BrandAsset], keep: UUID | None) -> None:
    """Switch off the marks this route uploaded to a kit, except the one kept. Bytes stay."""
    for asset in assets:
        if (
            asset.brand_kit_id == kit.id
            and asset.is_active
            and asset.id != keep
            and SYNC_TAG in (asset.tags or [])
        ):
            asset.is_active = False


async def _place_logo(
    want: DesiredKit,
    kit: BrandKit,
    client: Client,
    assets: list[BrandAsset],
    db: AsyncSession,
    storage: StorageClient,
) -> None:
    """Make ``kit.logos`` what the registry wants, uploading the mark only if its bytes are new."""
    if want.logo is None:
        _retire_sync_logos(kit, assets, keep=None)
        kit.logos = {}
        return

    logo = want.logo
    asset = _asset_for(logo, kit, assets)
    if asset is None:
        body = logo.mark.svg.encode("utf-8")
        asset_id = uuid4()
        filename = logo.mark.path.rsplit("/", 1)[-1]
        key = f"brand-kits/{client.slug}/{kit.version}/{logo.kind}/{asset_id.hex}_{filename}"
        try:
            storage_uri = await storage.put_object(
                key=key, body=body, content_type="image/svg+xml"
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Brand-kit sync could not store a mark: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to upload a mark to storage. Nothing was written.",
            ) from exc
        asset = BrandAsset(
            id=asset_id,
            brand_kit_id=kit.id,
            client_id=client.id,
            kind=logo.kind,
            variant=None,
            filename=filename,
            storage_uri=storage_uri,
            content_type="image/svg+xml",
            size_bytes=len(body),
            checksum=logo.mark.sha256,
            tags=[SYNC_TAG, logo.mark.path],
            is_active=True,
        )
        db.add(asset)
        assets.append(asset)
    _retire_sync_logos(kit, assets, keep=asset.id)
    kit.logos = {logo.variant: str(asset.id)}


def _stamp(want: DesiredKit, doc: SyncDocument, content_commit: str) -> dict[str, Any]:
    guidelines = _wanted_guidelines(want)
    guidelines["sync"] = {**guidelines["sync"], "registry": provenance(doc, content_commit)}
    return guidelines


# === The route =============================================================


async def _tenant_zero(db: AsyncSession) -> Client:
    """Tenant zero's ``Client``, from configuration. Never from the request."""
    org_id = get_settings().brand_kit_sync_tenant_org_id
    if org_id is None:  # the dependency refuses first; this keeps the route safe alone
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Brand-kit sync names no tenant (BRAND_KIT_SYNC_TENANT_ORG_ID is unset).",
        )
    result = await db.execute(select(Client).where(Client.janua_org_id == org_id))
    client = result.scalar_one_or_none()
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                "Tenant zero has no brand client, and this route creates none. A platform "
                "administrator onboards it with POST /v1/brand-kits/clients; then sync again."
            ),
        )
    if not client.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tenant zero's brand client is deactivated. Nothing was written.",
        )
    return client


@router.post("/sync", response_model=SyncResult)
async def sync_tenant_zero_kits(
    doc: SyncDocument,
    db: Annotated[AsyncSession, Depends(get_db)],
    principal: Annotated[JanuaUser, Depends(get_brand_kit_sync_principal)],
    storage: Annotated[StorageClient, Depends(get_storage)],
) -> SyncResult:
    """Make tenant zero's kits what the registry's document says: one for the house, one per brand.

    Machine only (scope ``ceq:brand-kit-sync``, a named client, tenant zero's
    organisation). With ``dry_run`` it answers what it would do and writes
    nothing. See the module's text for what it may and may not touch.
    """
    client = await _tenant_zero(db)

    # Every OTHER tenant's slug and name, to refuse a brand that carries one.
    # Only these two columns are read, and they never leave this function.
    others = await db.execute(
        select(Client.slug, Client.display_name).where(Client.id != client.id)
    )
    other_tenants = frozenset(
        value for row in others.all() for value in (row[0], slug(row[1])) if value
    )

    wanted: list[tuple[DesiredKit, list[str]]] = [
        (desired_house(doc), refusals_for_house(doc.house))
    ]
    wanted += [
        (desired_brand(doc, brand), refusals_for_brand(brand, other_tenants))
        for brand in doc.brands
    ]

    kits_result = await db.execute(select(BrandKit).where(BrandKit.client_id == client.id))
    kits = list(kits_result.scalars().all())
    assets_result = await db.execute(select(BrandAsset).where(BrandAsset.client_id == client.id))
    assets = list(assets_result.scalars().all())

    managed: dict[str, BrandKit] = {}
    for kit in kits:
        block = _sync_block(kit)
        if block is not None and isinstance(block.get("key"), str):
            managed[block["key"]] = kit
    by_name = {kit.name: kit for kit in kits}

    # A name the registry wants that a kit it did not write already holds: refuse
    # the whole document before anything is written.
    for want, reasons in wanted:
        holder = by_name.get(want.name)
        if not reasons and holder is not None and holder is not managed.get(want.key):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"A kit named {want.name!r} already exists for tenant zero and is not the "
                    f"registry's kit {want.key!r}. Rename or hand it over first. Nothing was written."
                ),
            )

    def _uploads(want: DesiredKit) -> bool:
        existing = managed.get(want.key)
        return want.logo is not None and (
            existing is None or _asset_for(want.logo, existing, assets) is None
        )

    needs_storage = any(_uploads(want) for want, reasons in wanted if not reasons)
    if needs_storage and not doc.dry_run and not storage.is_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Storage not configured, and a mark needs storing. Nothing was written.",
        )

    outcomes: list[KitOutcome] = []
    commit = doc.registry.commit

    for want, reasons in wanted:
        kit = managed.get(want.key)

        if reasons:
            switched_off = kit is not None and kit.is_active
            if switched_off and kit is not None and not doc.dry_run:
                kit.is_active = False
                kit.version += 1
            outcomes.append(
                KitOutcome(
                    key=want.key,
                    name=want.name,
                    outcome="refused",
                    kit_id=kit.id if kit is not None else None,
                    version=(
                        None
                        if kit is None
                        else kit.version + (1 if switched_off and doc.dry_run else 0)
                    ),
                    reasons=reasons,
                    deactivated=switched_off,
                )
            )
            continue

        if kit is None:
            if doc.dry_run:
                outcomes.append(
                    KitOutcome(key=want.key, name=want.name, outcome="created", version=1)
                )
                continue
            kit = BrandKit(
                id=uuid4(),
                client_id=client.id,
                name=want.name,
                description=want.description,
                version=1,
                palette=want.palette,
                typography=want.typography,
                logos={},
                guidelines=_stamp(want, doc, commit),
                is_active=True,
            )
            db.add(kit)
            await _place_logo(want, kit, client, assets, db, storage)
            outcomes.append(
                KitOutcome(
                    key=want.key, name=want.name, outcome="created", kit_id=kit.id, version=1
                )
            )
            continue

        if _content_as_wanted(want, kit, assets):
            stored = ((kit.guidelines or {}).get("sync") or {}).get("registry") or {}
            confirmed = provenance(doc, str(stored.get("content_commit") or commit))
            if stored != confirmed and not doc.dry_run:
                # The same content, confirmed by a later document: the stamp moves, the
                # version does not, because nothing a consumer aligns on has changed.
                kit.guidelines = _stamp(want, doc, confirmed["content_commit"])
            outcomes.append(
                KitOutcome(
                    key=want.key,
                    name=want.name,
                    outcome="unchanged",
                    kit_id=kit.id,
                    version=kit.version,
                )
            )
            continue

        if not doc.dry_run:
            kit.version += 1
            kit.name = want.name
            kit.description = want.description
            kit.palette = want.palette
            kit.typography = want.typography
            kit.guidelines = _stamp(want, doc, commit)
            kit.is_active = True
            await _place_logo(want, kit, client, assets, db, storage)
        outcomes.append(
            KitOutcome(
                key=want.key,
                name=want.name,
                outcome="updated",
                kit_id=kit.id,
                version=kit.version + (1 if doc.dry_run else 0),
            )
        )

    listed = {want.key for want, _ in wanted}
    for key, kit in managed.items():
        if key in listed or not kit.is_active:
            continue
        if not doc.dry_run:
            kit.is_active = False
            kit.version += 1
        outcomes.append(
            KitOutcome(
                key=key,
                name=kit.name,
                outcome="deactivated",
                kit_id=kit.id,
                version=kit.version + (1 if doc.dry_run else 0),
                reasons=["not_listed"],
            )
        )

    if not doc.dry_run:
        await db.flush()

    counts = {
        name: sum(1 for item in outcomes if item.outcome == name)
        for name in ("created", "updated", "unchanged", "refused", "deactivated")
    }
    counts["deactivated"] += sum(1 for item in outcomes if item.deactivated)
    logger.info(
        "Brand-kit sync by %s for %s at registry %s (dry_run=%s): %s",
        principal.client_id,
        client.slug,
        commit[:12],
        doc.dry_run,
        counts,
    )
    return SyncResult(
        dry_run=doc.dry_run,
        client_slug=client.slug,
        registry_commit=commit,
        kits=outcomes,
        counts=counts,
    )
