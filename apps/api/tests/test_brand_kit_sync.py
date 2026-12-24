"""Tests for the registry sync of tenant zero's brand kits (``POST /v1/brand-kits/sync``).

Coverage priorities (in order):
1. Who may call it, and that its scope opens nothing else: only the named
   machine client of tenant zero, with its own scope; a person, a render token
   and every other machine scope are refused; a token holding ONLY this scope
   gets nothing on any other route that an anonymous caller would not get.
2. Tenancy: the tenant comes from configuration, another tenant's rows are
   untouched, and a missing tenant is said plainly and not created.
3. The same document twice changes nothing; a changed one updates softly; a
   brand that leaves the document is deactivated, never deleted.
4. Refusals: a held name, a client's product, a client's name, a typeface with
   no licence, a mark that is not a drawing of ours, and any field outside the
   closed list.
5. The mapping onto a kit's columns, and the route-tree invariant.

Every route test goes through the real ``get_brand_kit_sync_principal``: only
``validate_token`` is replaced, so the gate itself is what answers.
"""

from __future__ import annotations

import copy
import hashlib
import re
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi import status
from sqlalchemy import func, select
from starlette.websockets import WebSocketDisconnect

import ceq_api.auth.janua as janua_module
from ceq_api import brand_kit_sync as sync
from ceq_api.auth.janua import JanuaUser, service_principal_id
from ceq_api.models import BrandAsset, BrandKit, Client

SYNC_SCOPE = "ceq:brand-kit-sync"
CLIENT_ID = "jnc_test_brand_kits"
URL = "/v1/brand-kits/sync"
BEARER = {"Authorization": "Bearer token"}
COMMIT_1 = "1" * 40
COMMIT_2 = "2" * 40

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h10v10z"/></svg>'
SVG_2 = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>'
OFL = {
    "id": "OFL-1.1",
    "source": "https://example.org/fonts/OFL.txt",
    "read_on": "2026-12-24",
}


# --- Fixtures ---------------------------------------------------------------


def mark(path: str = "ecosystem/brand/logos/avala.svg", svg: str = SVG) -> dict:
    return {"path": path, "sha256": hashlib.sha256(svg.encode()).hexdigest(), "svg": svg}


def brand(key: str, name: str, host: str, **over) -> dict:
    base = {
        "key": key,
        "name": name,
        "host": host,
        "products": [{"key": key, "name": name, "client_owned": False, "brand_hold": False}],
        "source": {
            "repository": f"madfam-org/{key}",
            "path": "DESIGN.md",
            "commit": "a" * 40,
            "notation": "hex",
        },
        "colours": {"ground": "#F4F7FB", "ink": "#0B1B33", "soft": "#3B4A63", "accent": "#1446A0"},
        "typeface": {
            "face": "'Archivo', sans-serif",
            "weight": 800,
            "google_fonts": ["Archivo:wdth,wght@62..125,100..900"],
            "licence": dict(OFL),
        },
        "mark": None,
        "mark_why": "Its repository holds no file of it.",
    }
    base.update(over)
    return base


def document(**over) -> dict:
    doc = {
        "schema": sync.SCHEMA,
        "registry": {
            "repository": "madfam-org/internal-devops",
            "commit": COMMIT_1,
            "brands_last_updated": "2026-12-24",
            "language_version": 1,
            "language_last_updated": "2026-12-24",
        },
        "house": {
            "name": "MADFAM design language",
            "mark": mark("ecosystem/brand/madfam-mark.svg"),
            "squash": 0.5773502691896258,
            "line": {"ink": "#111111", "join": "round", "cap": "round"},
            "plinth": {"radius": 190, "depth": 44},
            "grounds": {
                "sky": {"day": "#58326F", "night": "#1D1330", "text_day": "#FFFFFF", "text_night": "#F6F0FB"},
                "page": {"day": "#FFFFFF", "night": "#130C20", "text_day": "#111111", "text_night": "#F6F0FB"},
                "gold": {"day": "#EEBC15", "night": "#3D2C05", "text_day": "#111111", "text_night": "#FFEEC2"},
                "deep-forest": {"day": "#1B5322", "night": "#0C1F12", "text_day": "#FFFFFF", "text_night": "#EAF6EC"},
            },
            "typefaces": {
                "display": {"family": "Amarante", "fallback": "Georgia, serif", "weights": [400], "licence": dict(OFL)},
                "text": {"family": "Figtree", "fallback": "ui-sans-serif, system-ui, sans-serif", "weights": [400, 700], "licence": dict(OFL)},
            },
            "parent_line": {
                "entity": "Innovaciones MADFAM",
                "made_by": {"es": "Hecho por", "en": "Built by", "pt": "Feito por"},
            },
            "card": {"width": 1200, "height": 630},
            "floors": {"text": 4.5, "accent": 3.0},
        },
        "brands": [
            brand("nauta", "Nauta", "nauta.quest"),
            brand("avala", "Avala", "avala.studio", mark=mark(), mark_why=None),
        ],
    }
    doc.update(over)
    return doc


def machine(
    scopes: frozenset[str] = frozenset({SYNC_SCOPE}), client_id: str = CLIENT_ID, org_id=None
) -> JanuaUser:
    return JanuaUser(
        id=service_principal_id(client_id),
        email=f"{client_id}@service.auth.madfam.io",
        org_id=org_id,
        client_id=client_id,
        scopes=scopes,
        is_service_principal=True,
    )


@contextmanager
def token_is(who):
    """Whatever bearer token is sent validates as ``who`` (None: an invalid token)."""
    with patch("ceq_api.auth.janua.validate_token", AsyncMock(return_value=who)):
        yield


@pytest.fixture
def tenant_zero_org():
    return uuid4()


@pytest.fixture
def switched_on(monkeypatch, tenant_zero_org):
    """The sync as a deployment would switch it on: enabled, one client named, tenant zero set."""
    monkeypatch.setattr(janua_module.settings, "janua_enabled", True)
    monkeypatch.setattr(janua_module.settings, "brand_kit_sync_enabled", True)
    monkeypatch.setattr(janua_module.settings, "brand_kit_sync_client_ids", [CLIENT_ID])
    monkeypatch.setattr(janua_module.settings, "brand_kit_sync_tenant_org_id", tenant_zero_org)


@pytest.fixture
def syncer(tenant_zero_org):
    return machine(org_id=tenant_zero_org)


@pytest.fixture
def stored(mock_storage):
    """R2, recording what was put."""
    mock_storage.put_object = AsyncMock(side_effect=lambda key, body, content_type: f"r2://ceq-assets/{key}")
    return mock_storage


@pytest.fixture
async def tenants(db_session, tenant_zero_org, switched_on, stored):
    """Tenant zero with nothing, and a client tenant with a kit and an asset of its own."""
    zero = Client(janua_org_id=tenant_zero_org, slug="madfam", display_name="MADFAM")
    other = Client(janua_org_id=uuid4(), slug="acme-studio", display_name="Acme Studio")
    db_session.add_all([zero, other])
    await db_session.flush()
    other_kit = BrandKit(
        client_id=other.id,
        name="Nauta",  # the same NAME as one of ours, in another tenant
        version=3,
        palette={"brand": "#00AA00"},
        typography={},
        logos={},
        guidelines={"tagline": "Theirs"},
        is_active=True,
    )
    db_session.add(other_kit)
    await db_session.flush()
    return {"zero": zero, "other": other, "other_kit": other_kit}


async def kits_of(db_session, client) -> dict[str, BrandKit]:
    result = await db_session.execute(select(BrandKit).where(BrandKit.client_id == client.id))
    return {kit.guidelines["sync"]["key"]: kit for kit in result.scalars().all() if "sync" in kit.guidelines}


async def count(db_session, model) -> int:
    return (await db_session.execute(select(func.count()).select_from(model))).scalar() or 0


async def send(async_client, who, doc):
    with token_is(who):
        return await async_client.post(URL, json=doc, headers=BEARER)


# === Who may sync ==========================================================


class TestWhoMaySync:
    async def test_the_named_client_of_tenant_zero_is_accepted(self, async_client, tenants, syncer):
        resp = await send(async_client, syncer, document())
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["client_slug"] == "madfam"

    @pytest.mark.parametrize("admin", [False, True])
    async def test_a_person_is_refused_even_an_administrator(
        self, async_client, tenants, tenant_zero_org, admin
    ):
        person = JanuaUser(
            id=uuid4(), email="p@madfam.io", org_id=tenant_zero_org, roles=["admin"], platform_admin=admin
        )
        resp = await send(async_client, person, document())
        assert resp.status_code == status.HTTP_403_FORBIDDEN
        assert "machine credentials only" in resp.json()["detail"]

    @pytest.mark.parametrize("scope", ["ceq:render", "ceq:worker", "ceq:produce", "ceq:brand-kits:sync"])
    async def test_no_other_scope_implies_it(self, async_client, tenants, tenant_zero_org, scope):
        resp = await send(async_client, machine(frozenset({scope}), org_id=tenant_zero_org), document())
        assert resp.status_code == status.HTTP_403_FORBIDDEN
        assert SYNC_SCOPE in resp.json()["detail"]

    async def test_the_scope_without_being_named_is_refused(self, async_client, tenants, tenant_zero_org):
        resp = await send(async_client, machine(client_id="someone-else", org_id=tenant_zero_org), document())
        assert resp.status_code == status.HTTP_403_FORBIDDEN
        assert "not named" in resp.json()["detail"]

    async def test_a_client_of_another_tenant_is_refused(self, async_client, tenants, db_session):
        theirs = machine(org_id=tenants["other"].janua_org_id)
        resp = await send(async_client, theirs, document())
        assert resp.status_code == status.HTTP_403_FORBIDDEN
        assert "tenant zero" in resp.json()["detail"]
        assert await count(db_session, BrandKit) == 1  # only the other tenant's own kit

    async def test_a_client_with_no_organisation_is_refused(self, async_client, tenants):
        resp = await send(async_client, machine(org_id=None), document())
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    async def test_no_credentials_is_401(self, async_client, tenants):
        resp = await async_client.post(URL, json=document())
        assert resp.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_an_invalid_token_is_401(self, async_client, tenants):
        resp = await send(async_client, None, document())
        assert resp.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_it_is_off_by_default(self, async_client, tenants, syncer, monkeypatch):
        from ceq_api.config import Settings

        assert Settings.model_fields["brand_kit_sync_enabled"].default is False
        assert Settings.model_fields["brand_kit_sync_client_ids"].default == []
        assert Settings.model_fields["brand_kit_sync_tenant_org_id"].default is None
        monkeypatch.setattr(janua_module.settings, "brand_kit_sync_enabled", False)
        resp = await send(async_client, syncer, document())
        assert resp.status_code == status.HTTP_503_SERVICE_UNAVAILABLE

    async def test_no_tenant_configured_is_503(self, async_client, tenants, syncer, monkeypatch):
        monkeypatch.setattr(janua_module.settings, "brand_kit_sync_tenant_org_id", None)
        resp = await send(async_client, syncer, document())
        assert resp.status_code == status.HTTP_503_SERVICE_UNAVAILABLE

    async def test_no_development_bypass(self, async_client, tenants, monkeypatch, db_session):
        """With Janua off, the human routes hand out a mock user. This one hands out nothing."""
        monkeypatch.setattr(janua_module.settings, "janua_enabled", False)
        assert (await async_client.post(URL, json=document())).status_code == 401
        assert (await async_client.post(URL, json=document(), headers=BEARER)).status_code == 403
        assert await kits_of(db_session, tenants["zero"]) == {}


# === The scope opens nothing else ==========================================


@pytest.fixture
def real_gates(app, switched_on):
    """The app with its real auth dependencies: the fixture's stand-in user is taken away."""
    from ceq_api.auth import get_current_user, get_service_or_user

    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_service_or_user, None)
    return app


class TestTheScopeOpensNothingElse:
    async def test_every_other_route_gives_it_no_more_than_a_stranger(
        self, real_gates, async_client, tenants, syncer
    ):
        """Walk the whole API with a token that holds ONLY the sync scope.

        A route that turns a stranger away (401) must turn this token away too
        (403). A route that serves a stranger must answer this token exactly as
        it answers the stranger. Either way the scope bought nothing.
        """
        refused = 0
        for path, methods in real_gates.openapi()["paths"].items():
            for verb in methods:
                if (path, verb) == (URL, "post"):
                    continue
                url = re.sub(r"\{[^}]+\}", str(uuid4()), path)
                body = {"json": {}} if verb in {"post", "put", "patch"} else {}
                stranger = await async_client.request(verb.upper(), url, **body)
                with token_is(syncer):
                    ours = await async_client.request(verb.upper(), url, headers=BEARER, **body)
                if stranger.status_code == status.HTTP_401_UNAUTHORIZED:
                    assert ours.status_code == status.HTTP_403_FORBIDDEN, (verb, path, ours.status_code)
                    refused += 1
                else:
                    assert ours.status_code == stranger.status_code, (verb, path, ours.status_code)
        assert refused >= 40  # the walk met the guarded surface, not an empty schema

    @pytest.mark.parametrize(
        ("verb", "path"),
        [
            ("get", "/v1/brand-kits"),
            ("post", "/v1/brand-kits"),
            ("get", "/v1/brand-kits/me/client"),
            ("post", "/v1/brand-kits/clients"),
            ("get", "/v1/brand-kits/{id}"),
            ("patch", "/v1/brand-kits/{id}"),
            ("get", "/v1/brand-kits/{id}/tokens"),
            ("get", "/v1/brand-kits/{id}/assets"),
            ("post", "/v1/render/card"),
            ("post", "/v1/productions/"),
            ("post", "/v1/worker/lease"),
        ],
    )
    async def test_named_routes_refuse_it(self, real_gates, async_client, tenants, syncer, verb, path):
        with token_is(syncer):
            resp = await async_client.request(
                verb.upper(), path.replace("{id}", str(tenants["other_kit"].id)), headers=BEARER, json={}
            )
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_the_job_stream_socket_refuses_it(self, real_gates, client, syncer):
        seen = AsyncMock(return_value=syncer)  # the socket validates its own query token
        with patch("ceq_api.routers.jobs.validate_token", seen):
            with pytest.raises(WebSocketDisconnect) as closed:
                with client.websocket_connect(f"/v1/jobs/{uuid4()}/stream?token=t"):
                    pass
        seen.assert_awaited_once()
        assert closed.value.code == 4003


# === Tenancy ===============================================================


class TestTenancy:
    async def test_another_tenant_is_untouched(self, async_client, tenants, syncer, db_session):
        resp = await send(async_client, syncer, document())
        assert resp.status_code == status.HTTP_200_OK

        other_kit = tenants["other_kit"]
        await db_session.refresh(other_kit)
        assert (other_kit.name, other_kit.version, other_kit.is_active) == ("Nauta", 3, True)
        assert other_kit.palette == {"brand": "#00AA00"}
        assert other_kit.guidelines == {"tagline": "Theirs"}

        zero = tenants["zero"]
        everything = (await db_session.execute(select(BrandKit))).scalars().all()
        assert {kit.client_id for kit in everything if kit.id != other_kit.id} == {zero.id}
        assets = (await db_session.execute(select(BrandAsset))).scalars().all()
        assert assets and {asset.client_id for asset in assets} == {zero.id}
        for asset in assets:
            assert asset.storage_uri.startswith("r2://ceq-assets/brand-kits/madfam/")

    @pytest.mark.parametrize("field", ["client_id", "janua_org_id", "tenant", "org_id", "client_slug"])
    async def test_the_request_cannot_name_a_tenant(self, async_client, tenants, syncer, db_session, field):
        resp = await send(async_client, syncer, document(**{field: str(tenants["other"].janua_org_id)}))
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert await kits_of(db_session, tenants["zero"]) == {}

    async def test_no_tenant_zero_row_is_said_plainly_and_none_is_made(
        self, async_client, db_session, switched_on, syncer, stored
    ):
        resp = await send(async_client, syncer, document())
        assert resp.status_code == status.HTTP_404_NOT_FOUND
        assert "Tenant zero has no brand client" in resp.json()["detail"]
        assert "POST /v1/brand-kits/clients" in resp.json()["detail"]
        assert await count(db_session, Client) == 0
        assert await count(db_session, BrandKit) == 0

    async def test_a_deactivated_tenant_zero_is_refused(self, async_client, tenants, syncer, db_session):
        tenants["zero"].is_active = False
        await db_session.flush()
        resp = await send(async_client, syncer, document())
        assert resp.status_code == status.HTTP_409_CONFLICT
        assert await kits_of(db_session, tenants["zero"]) == {}

    async def test_a_persons_kit_of_the_same_name_stops_the_whole_document(
        self, async_client, tenants, syncer, db_session, stored
    ):
        by_hand = BrandKit(
            client_id=tenants["zero"].id, name="Nauta", version=1, palette={"brand": "#123456"},
            typography={}, logos={}, guidelines={}, is_active=True,
        )  # fmt: skip
        db_session.add(by_hand)
        await db_session.flush()
        resp = await send(async_client, syncer, document())
        assert resp.status_code == status.HTTP_409_CONFLICT
        assert "Nothing was written" in resp.json()["detail"]
        assert await kits_of(db_session, tenants["zero"]) == {}
        assert by_hand.palette == {"brand": "#123456"} and by_hand.version == 1
        stored.put_object.assert_not_called()


# === The same document twice ===============================================


class TestIdempotence:
    async def test_first_call_creates_second_changes_nothing(
        self, async_client, tenants, syncer, db_session, stored
    ):
        first = await send(async_client, syncer, document())
        assert first.json()["counts"] == {
            "created": 3, "updated": 0, "unchanged": 0, "refused": 0, "deactivated": 0,
        }  # fmt: skip
        kits = await kits_of(db_session, tenants["zero"])
        before = {key: (kit.version, kit.updated_at, copy.deepcopy(kit.guidelines)) for key, kit in kits.items()}
        puts, assets = stored.put_object.await_count, await count(db_session, BrandAsset)
        assert puts == 2  # the house's mark and Avala's

        second = await send(async_client, syncer, document())
        assert second.status_code == status.HTTP_200_OK
        assert second.json()["counts"] == {
            "created": 0, "updated": 0, "unchanged": 3, "refused": 0, "deactivated": 0,
        }  # fmt: skip
        for key, kit in (await kits_of(db_session, tenants["zero"])).items():
            await db_session.refresh(kit)
            assert (kit.version, kit.updated_at, kit.guidelines) == before[key], key
            assert kit.version == 1
        assert stored.put_object.await_count == puts
        assert await count(db_session, BrandAsset) == assets
        assert await count(db_session, BrandKit) == 4  # three of ours and the other tenant's

    async def test_a_changed_brand_bumps_only_itself(self, async_client, tenants, syncer, db_session):
        await send(async_client, syncer, document())
        doc = document()
        doc["brands"][0]["colours"]["accent"] = "#0A2A66"
        doc["registry"]["commit"] = COMMIT_2
        resp = await send(async_client, syncer, doc)
        outcomes = {kit["key"]: (kit["outcome"], kit["version"]) for kit in resp.json()["kits"]}
        assert outcomes == {
            sync.HOUSE_KEY: ("unchanged", 1), "nauta": ("updated", 2), "avala": ("unchanged", 1),
        }  # fmt: skip
        kits = await kits_of(db_session, tenants["zero"])
        assert kits["nauta"].palette["accent"] == "#0A2A66"
        assert kits["nauta"].guidelines["sync"]["registry"]["content_commit"] == COMMIT_2

    async def test_a_later_document_with_the_same_content_moves_the_stamp_not_the_version(
        self, async_client, tenants, syncer, db_session
    ):
        await send(async_client, syncer, document())
        doc = document()
        doc["registry"]["commit"] = COMMIT_2
        resp = await send(async_client, syncer, doc)
        assert resp.json()["counts"]["unchanged"] == 3
        for kit in (await kits_of(db_session, tenants["zero"])).values():
            assert kit.version == 1
            assert kit.guidelines["sync"]["registry"]["content_commit"] == COMMIT_1
            assert kit.guidelines["sync"]["registry"]["checked_commit"] == COMMIT_2

    async def test_a_dry_run_writes_nothing(self, async_client, tenants, syncer, db_session, stored):
        resp = await send(async_client, syncer, document(dry_run=True))
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["dry_run"] is True
        assert resp.json()["counts"]["created"] == 3
        assert await kits_of(db_session, tenants["zero"]) == {}
        assert await count(db_session, BrandAsset) == 0
        stored.put_object.assert_not_called()

    async def test_a_dry_run_over_existing_kits_says_what_would_change(
        self, async_client, tenants, syncer, db_session
    ):
        await send(async_client, syncer, document())
        doc = document(dry_run=True, brands=[brand("nauta", "Nauta Marina", "nauta.quest")])
        resp = await send(async_client, syncer, doc)
        outcomes = {kit["key"]: (kit["outcome"], kit["version"]) for kit in resp.json()["kits"]}
        assert outcomes == {
            sync.HOUSE_KEY: ("unchanged", 1), "nauta": ("updated", 2), "avala": ("deactivated", 2),
        }  # fmt: skip
        kits = await kits_of(db_session, tenants["zero"])
        assert (kits["nauta"].name, kits["nauta"].version) == ("Nauta", 1)
        assert (kits["avala"].is_active, kits["avala"].version) == (True, 1)

    async def test_a_hand_edit_is_overwritten(self, async_client, tenants, syncer, db_session):
        await send(async_client, syncer, document())
        kits = await kits_of(db_session, tenants["zero"])
        kits["nauta"].palette = {**kits["nauta"].palette, "accent": "#FF0000"}
        await db_session.flush()
        resp = await send(async_client, syncer, document())
        assert {k["key"]: k["outcome"] for k in resp.json()["kits"]}["nauta"] == "updated"
        assert kits["nauta"].palette["accent"] == "#1446A0"
        assert kits["nauta"].version == 2


# === Soft, never destructive ===============================================


class TestSoftDeactivation:
    async def test_a_brand_that_leaves_is_deactivated_not_deleted(
        self, async_client, tenants, syncer, db_session
    ):
        await send(async_client, syncer, document())
        by_hand = BrandKit(
            client_id=tenants["zero"].id, name="Campaign", version=1, palette={}, typography={},
            logos={}, guidelines={}, is_active=True,
        )  # fmt: skip
        db_session.add(by_hand)
        await db_session.flush()
        rows = await count(db_session, BrandKit)

        resp = await send(async_client, syncer, document(brands=[brand("nauta", "Nauta", "nauta.quest")]))
        gone = next(kit for kit in resp.json()["kits"] if kit["key"] == "avala")
        assert (gone["outcome"], gone["reasons"], gone["version"]) == ("deactivated", ["not_listed"], 2)

        kits = await kits_of(db_session, tenants["zero"])
        assert (kits["avala"].is_active, kits["avala"].version) == (False, 2)
        assert kits["avala"].palette["accent"] == "#1446A0"  # its content is kept
        assert await count(db_session, BrandKit) == rows  # no row was deleted
        assert await count(db_session, BrandAsset) == 2  # nor a file's record
        assert (by_hand.is_active, by_hand.version) == (True, 1)  # a person's kit is not ours to switch off

        again = await send(async_client, syncer, document(brands=[brand("nauta", "Nauta", "nauta.quest")]))
        assert again.json()["counts"]["deactivated"] == 0  # already off: nothing to do, no bump
        assert kits["avala"].version == 2

    async def test_a_brand_that_returns_is_the_same_row_switched_on(
        self, async_client, tenants, syncer, db_session
    ):
        await send(async_client, syncer, document())
        first_id = (await kits_of(db_session, tenants["zero"]))["avala"].id
        await send(async_client, syncer, document(brands=[brand("nauta", "Nauta", "nauta.quest")]))
        resp = await send(async_client, syncer, document())
        back = next(kit for kit in resp.json()["kits"] if kit["key"] == "avala")
        assert (back["outcome"], back["version"], back["kit_id"]) == ("updated", 3, str(first_id))
        assert (await kits_of(db_session, tenants["zero"]))["avala"].is_active is True

    async def test_a_new_mark_supersedes_the_old_one_softly(
        self, async_client, tenants, syncer, db_session, stored
    ):
        await send(async_client, syncer, document())
        kits = await kits_of(db_session, tenants["zero"])
        old_id = kits["avala"].logos["primary"]

        doc = document()
        doc["brands"][1]["mark"] = mark(svg=SVG_2)
        resp = await send(async_client, syncer, doc)
        assert {k["key"]: k["outcome"] for k in resp.json()["kits"]}["avala"] == "updated"

        new_id = kits["avala"].logos["primary"]
        assert new_id != old_id
        assets = {
            str(a.id): a for a in (await db_session.execute(select(BrandAsset))).scalars().all()
        }
        assert assets[old_id].is_active is False  # kept, switched off
        assert assets[new_id].is_active is True
        assert assets[new_id].checksum == hashlib.sha256(SVG_2.encode()).hexdigest()
        assert assets[new_id].content_type == "image/svg+xml"
        assert stored.put_object.await_count == 3
        key = stored.put_object.await_args.kwargs["key"]
        assert key.startswith("brand-kits/madfam/2/logo-primary/") and key.endswith("_avala.svg")

    async def test_a_mark_that_is_withdrawn_leaves_no_logo(self, async_client, tenants, syncer, db_session):
        await send(async_client, syncer, document())
        doc = document()
        doc["brands"][1].update(mark=None, mark_why="Its file was withdrawn.")
        await send(async_client, syncer, doc)
        kits = await kits_of(db_session, tenants["zero"])
        assert kits["avala"].logos == {}
        assert kits["avala"].guidelines["mark"] == {"why": "Its file was withdrawn."}
        assets = (await db_session.execute(select(BrandAsset))).scalars().all()
        assert [a.is_active for a in assets if a.kind == "logo-primary"] == [False]


# === Refusals ==============================================================


def _with(path: list, value) -> dict:
    """The document with one value replaced, at brand 0 (``brands.0…``) or anywhere."""
    doc = document()
    node = doc
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = value
    return doc


EVIL = {
    "script": '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
    "handler": '<svg xmlns="http://www.w3.org/2000/svg" onload="x()"><path d="M0 0"/></svg>',
    "picture": '<svg xmlns="http://www.w3.org/2000/svg"><image href="https://elsewhere.example/a.png"/></svg>',
    "page": '<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><p>hi</p></foreignObject></svg>',
    "outside": '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(https://elsewhere.example/p)"/></svg>',
    "entity": '<!DOCTYPE svg [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg"><text>&a;</text></svg>',
    "not-svg": "<html><body>a logo</body></html>",
    "not-xml": "PNG\x1a not a drawing <",
}


class TestRefusals:
    @pytest.mark.parametrize(
        ("path", "value", "reason"),
        [
            (["brands", 0, "products", 0, "brand_hold"], True, sync.BRAND_HOLD),
            (["brands", 0, "products", 0, "name"], "Census (working name)", sync.BRAND_HOLD),
            (["brands", 0, "name"], "Nauta (Working Name)", sync.BRAND_HOLD),
            (["brands", 0, "products", 0, "client_owned"], True, sync.CLIENT_OWNED),
            (["brands", 0, "name"], "Acme Studio", sync.CLIENT_NAME),
            (["brands", 0, "typeface", "licence"], None, sync.LICENCE_EMPTY),
            (["brands", 0, "typeface", "licence", "id"], "  ", sync.LICENCE_EMPTY),
            (["brands", 0, "typeface", "licence", "source"], None, sync.LICENCE_EMPTY),
        ],
    )
    async def test_a_brand_that_may_have_no_kit_gets_none(
        self, async_client, tenants, syncer, db_session, path, value, reason
    ):
        resp = await send(async_client, syncer, _with(path, value))
        assert resp.status_code == status.HTTP_200_OK
        refused = resp.json()["kits"][1]
        assert (refused["key"], refused["outcome"], refused["kit_id"]) == ("nauta", "refused", None)
        assert reason in refused["reasons"]
        kits = await kits_of(db_session, tenants["zero"])
        assert set(kits) == {sync.HOUSE_KEY, "avala"}  # the others are written; this one is not

    async def test_a_brand_keyed_as_another_tenant_is_refused(self, async_client, tenants, syncer):
        doc = document(brands=[brand("acme-studio", "Estudio", "estudio.example")])
        resp = await send(async_client, syncer, doc)
        assert resp.json()["kits"][1]["reasons"] == [sync.CLIENT_NAME]

    async def test_a_device_stack_needs_a_record_but_no_address(self, async_client, tenants, syncer):
        doc = _with(
            ["brands", 0, "typeface"],
            {
                "face": "ui-monospace, 'SF Mono', Menlo, monospace",
                "weight": 700,
                "google_fonts": [],
                "licence": {"id": sync.DEVICE_STACK, "source": None, "read_on": "2026-12-24"},
            },
        )
        resp = await send(async_client, syncer, doc)
        assert resp.json()["kits"][1]["outcome"] == "created"

    @pytest.mark.parametrize("face", ["display", "text"])
    async def test_a_house_typeface_with_no_licence_refuses_the_house_kit(
        self, async_client, tenants, syncer, db_session, face
    ):
        resp = await send(async_client, syncer, _with(["house", "typefaces", face, "licence"], None))
        house = resp.json()["kits"][0]
        assert (house["key"], house["outcome"], house["reasons"]) == (
            sync.HOUSE_KEY, "refused", [sync.LICENCE_EMPTY],
        )  # fmt: skip
        assert set(await kits_of(db_session, tenants["zero"])) == {"nauta", "avala"}

    async def test_todays_registry_would_be_refused_whole(self, async_client, tenants, syncer, db_session):
        """Every licence is empty today, so a real sync writes no kit at all."""
        doc = document()
        doc["house"]["typefaces"]["display"]["licence"] = None
        doc["house"]["typefaces"]["text"]["licence"] = None
        for one in doc["brands"]:
            one["typeface"]["licence"] = None
        resp = await send(async_client, syncer, doc)
        assert resp.json()["counts"] == {
            "created": 0, "updated": 0, "unchanged": 0, "refused": 3, "deactivated": 0,
        }  # fmt: skip
        assert await kits_of(db_session, tenants["zero"]) == {}

    @pytest.mark.parametrize("what", sorted(EVIL))
    async def test_a_mark_that_does_more_than_draw_is_refused(
        self, async_client, tenants, syncer, db_session, stored, what
    ):
        doc = document()
        doc["brands"][1]["mark"] = mark(svg=EVIL[what])
        resp = await send(async_client, syncer, doc)
        refused = resp.json()["kits"][2]
        assert (refused["key"], refused["outcome"], refused["reasons"]) == (
            "avala", "refused", [sync.MARK_NOT_OURS],
        )  # fmt: skip
        assert "avala" not in await kits_of(db_session, tenants["zero"])
        assert stored.put_object.await_count == 1  # the house's mark only

    async def test_a_mark_whose_text_is_not_its_digest_is_refused(self, async_client, tenants, syncer):
        doc = document()
        doc["brands"][1]["mark"]["svg"] = SVG_2  # the digest still names the first drawing
        resp = await send(async_client, syncer, doc)
        assert resp.json()["kits"][2]["reasons"] == [sync.MARK_NOT_OURS]

    async def test_a_bad_house_mark_refuses_the_house_kit(self, async_client, tenants, syncer):
        doc = document()
        doc["house"]["mark"] = mark("ecosystem/brand/madfam-mark.svg", EVIL["script"])
        resp = await send(async_client, syncer, doc)
        assert resp.json()["kits"][0]["reasons"] == [sync.MARK_NOT_OURS]

    async def test_a_refused_brand_that_had_a_kit_loses_it_softly(
        self, async_client, tenants, syncer, db_session
    ):
        await send(async_client, syncer, document())
        resp = await send(async_client, syncer, _with(["brands", 0, "products", 0, "brand_hold"], True))
        held = resp.json()["kits"][1]
        assert (held["outcome"], held["deactivated"], held["version"]) == ("refused", True, 2)
        assert resp.json()["counts"]["deactivated"] == 1
        kit = (await kits_of(db_session, tenants["zero"]))["nauta"]
        assert (kit.is_active, kit.version) == (False, 2)

    @pytest.mark.parametrize(
        ("path", "value"),
        [
            (["extra"], 1),
            (["registry", "branch"], "main"),
            (["house", "tagline"], "A line nobody ruled"),
            (["house", "grounds", "sky", "glow"], "#FFFFFF"),
            (["house", "typefaces", "mono"], {"family": "X", "fallback": "y", "weights": [400]}),
            (["brands", 0, "tagline"], "A line"),
            (["brands", 0, "colours", "brand"], "#000000"),
            (["brands", 0, "typeface", "file"], "https://elsewhere.example/font.woff2"),
            (["brands", 0, "typeface", "licence", "note"], "trust me"),
            (["brands", 0, "products", 0, "owner"], "someone"),
            (["brands", 0, "source", "branch"], "main"),
            (["brands", 1, "mark", "url"], "https://elsewhere.example/logo.svg"),
        ],
    )
    async def test_a_field_outside_the_closed_list_refuses_the_document(
        self, async_client, tenants, syncer, db_session, stored, path, value
    ):
        resp = await send(async_client, syncer, _with(path, value))
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert await kits_of(db_session, tenants["zero"]) == {}
        stored.put_object.assert_not_called()

    @pytest.mark.parametrize(
        ("path", "value"),
        [
            (["schema"], "madfam-brand-kits-sync/v2"),
            (["registry", "repository"], "someone/else"),
            (["registry", "commit"], "main"),
            (["brands", 0, "colours", "accent"], "blue"),
            (["brands", 0, "host"], "https://nauta.quest/"),
            (["brands", 0, "source", "repository"], "another-org/nauta"),
            (["brands", 1, "mark", "path"], "ecosystem/registry/../../etc/passwd.svg"),
            (["brands", 1, "mark", "path"], "ecosystem/brand/../../clients/logo.svg"),
            (["brands", 1, "mark", "path"], "ecosystem/brand/logos/../../registry/x.svg"),
            (["house", "mark", "path"], "ecosystem/brand/../madfam-mark.svg"),
            (["brands", 1, "mark", "path"], "clients/acme/logo.svg"),
            (["brands", 1, "mark_why"], "And a reason as well."),
            (["brands", 0, "mark_why"], None),
            (["brands", 1, "key"], "nauta"),
            (["brands", 1, "key"], sync.HOUSE_KEY),
            (["house", "grounds"], {"lilac": {"day": "#E9DEF1", "night": "#2A1C3D", "text_day": "#111111", "text_night": "#F6F0FB"}}),
        ],
    )
    async def test_a_malformed_document_is_refused_whole(
        self, async_client, tenants, syncer, db_session, path, value
    ):
        resp = await send(async_client, syncer, _with(path, value))
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert await kits_of(db_session, tenants["zero"]) == {}

    async def test_storage_down_writes_nothing(self, async_client, tenants, syncer, db_session, stored):
        stored.is_configured = False
        resp = await send(async_client, syncer, document())
        assert resp.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert await kits_of(db_session, tenants["zero"]) == {}


class TestSvgRule:
    def test_a_plain_drawing_passes(self):
        assert sync.svg_faults(SVG) == []
        assert sync.svg_faults('<?xml version="1.0"?>\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "x">' + SVG) == []
        inner = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><defs><path id="a" d="M0 0"/></defs><use xlink:href="#a" fill="url(#g)"/></svg>'
        assert sync.svg_faults(inner) == []

    @pytest.mark.parametrize("what", sorted(EVIL))
    def test_each_fault_is_named(self, what):
        assert sync.svg_faults(EVIL[what])


# === The mapping ===========================================================


class TestMapping:
    async def test_the_house_kit(self, async_client, tenants, syncer, db_session):
        await send(async_client, syncer, document())
        kit = (await kits_of(db_session, tenants["zero"]))[sync.HOUSE_KEY]
        assert kit.name == "MADFAM design language"
        assert kit.palette["sky"] == {"light": "#58326F", "dark": "#1D1330"}
        assert kit.palette["onSky"] == {"light": "#FFFFFF", "dark": "#F6F0FB"}
        assert kit.palette["deepForest"] == {"light": "#1B5322", "dark": "#0C1F12"}
        assert kit.palette["onDeepForest"] == {"light": "#FFFFFF", "dark": "#EAF6EC"}
        assert kit.palette["brand"] == kit.palette["sky"]
        assert kit.palette["accent"] == kit.palette["gold"]
        assert kit.palette["bg"] == kit.palette["page"]
        assert kit.palette["ink"] == {"light": "#111111", "dark": "#F6F0FB"}
        assert kit.palette["line"] == "#111111"
        assert kit.typography["heading"] == {
            "family": "Amarante", "fallback": "Georgia, serif", "weights": [400], "licence": OFL,
        }  # fmt: skip
        assert kit.typography["body"]["family"] == "Figtree"
        assert kit.typography["body"]["weights"] == [400, 700]
        assert set(kit.logos) == {"mark"}
        g = kit.guidelines
        assert g["geometry"] == {
            "squash": 0.5773502691896258,
            "line": {"ink": "#111111", "join": "round", "cap": "round"},
            "plinth": {"radius": 190, "depth": 44},
        }
        assert g["parent_line"]["made_by"] == {"es": "Hecho por", "en": "Built by", "pt": "Feito por"}
        assert g["card"] == {"width": 1200, "height": 630}
        assert g["floors"] == {"text": 4.5, "accent": 3.0}
        assert g["mark"]["path"] == "ecosystem/brand/madfam-mark.svg"
        assert g["sync"] == {
            "managed_by": sync.MANAGED_BY,
            "schema": sync.SCHEMA,
            "key": sync.HOUSE_KEY,
            "kind": "house",
            "registry": {
                "repository": "madfam-org/internal-devops",
                "content_commit": COMMIT_1,
                "checked_commit": COMMIT_1,
                "brands_last_updated": "2026-12-24",
                "language_version": 1,
                "language_last_updated": "2026-12-24",
            },
        }
        assert "tagline" not in g and "voice" not in g

    async def test_a_brand_kit(self, async_client, tenants, syncer, db_session):
        await send(async_client, syncer, document())
        kits = await kits_of(db_session, tenants["zero"])
        kit = kits["nauta"]
        assert kit.palette == {"bg": "#F4F7FB", "ink": "#0B1B33", "muted": "#3B4A63", "accent": "#1446A0"}
        assert kit.typography == {
            "heading": {
                "family": "Archivo",
                "fallback": "sans-serif",
                "weights": [800],
                "stack": "'Archivo', sans-serif",
                "google_fonts": ["Archivo:wdth,wght@62..125,100..900"],
                "licence": OFL,
            }
        }
        assert kit.logos == {}
        g = kit.guidelines
        assert g["host"] == "nauta.quest"
        assert g["products"] == [{"key": "nauta", "name": "Nauta"}]
        assert g["source"] == {
            "repository": "madfam-org/nauta", "path": "DESIGN.md", "commit": "a" * 40, "notation": "hex",
        }  # fmt: skip
        assert g["mark"] == {"why": "Its repository holds no file of it."}
        assert g["parent_line"]["entity"] == "Innovaciones MADFAM"
        assert g["floors"] == {"text": 4.5, "accent": 3.0}
        assert g["sync"]["kind"] == "brand" and g["sync"]["key"] == "nauta"

        with_mark = kits["avala"]
        assert set(with_mark.logos) == {"primary"}
        assert with_mark.guidelines["mark"]["path"] == "ecosystem/brand/logos/avala.svg"

    def test_a_face_is_split_into_its_family_and_the_rest(self):
        assert sync.split_face("'Archivo', sans-serif") == ("Archivo", "sans-serif")
        assert sync.split_face("'Cardo', Georgia, serif") == ("Cardo", "Georgia, serif")
        assert sync.split_face("ui-monospace, 'SF Mono', Menlo, monospace") == (
            "ui-monospace", "'SF Mono', Menlo, monospace",
        )  # fmt: skip
        assert sync.split_face("'Inter Tight', Inter, system-ui, sans-serif") == (
            "Inter Tight", "Inter, system-ui, sans-serif",
        )  # fmt: skip
        assert sync.split_face("Georgia") == ("Georgia", None)

    async def test_a_person_of_tenant_zero_reads_the_synced_kit_through_the_token_export(
        self, app, async_client, tenants, syncer, db_session, tenant_zero_org
    ):
        """The copy is an ordinary kit: the consumer contract serves it, logo and all."""
        from ceq_api.auth import get_current_user

        await send(async_client, syncer, document())
        kit = (await kits_of(db_session, tenants["zero"]))["avala"]

        async def person():
            return JanuaUser(id=uuid4(), email="p@madfam.io", org_id=tenant_zero_org, roles=["user"])

        app.dependency_overrides[get_current_user] = person
        resp = await async_client.get(f"/v1/brand-kits/{kit.id}/tokens")
        assert resp.status_code == status.HTTP_200_OK
        body = resp.json()
        assert body["client_slug"] == "madfam" and body["version"] == 1
        assert body["palette"]["accent"] == "#1446A0"
        assert body["logos"]["primary"]["content_type"] == "image/svg+xml"
        assert body["guidelines"]["sync"]["registry"]["content_commit"] == COMMIT_1


# === Route tree ============================================================


class TestRouteTree:
    def test_no_put_or_delete_on_the_brand_kit_surface(self, app):
        offenders = [
            (path, verb)
            for path, methods in app.openapi()["paths"].items()
            if path.startswith("/v1/brand-kits")
            for verb in methods
            if verb.lower() in {"put", "delete"}
        ]
        assert offenders == []

    def test_the_sync_route_is_one_post(self, app):
        paths = app.openapi()["paths"]
        assert set(paths[URL]) == {"post"}
        assert [path for path in paths if "sync" in path] == [URL]

    def test_the_sync_route_names_no_tenant_anywhere(self, app):
        """Not in its path, not in its query, and not in any field of its document."""
        operation = app.openapi()["paths"][URL]["post"]
        assert "{" not in URL
        assert operation.get("parameters", []) == []
        fields: set[str] = set()

        def walk(node):
            if isinstance(node, dict):
                fields.update(node.get("properties", {}))
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(sync.SyncDocument.model_json_schema())
        assert fields  # the walk read the schema
        assert not {f for f in fields if re.search(r"tenant|client_id|client_slug|org", f)}

    def test_only_the_sync_route_uses_the_sync_gate(self):
        """Guard against a later edit handing the machine a second route."""
        import inspect

        from ceq_api import routers

        users = []
        for name in sorted(vars(routers)):
            module = getattr(routers, name)
            if inspect.ismodule(module) and "get_brand_kit_sync_principal" in inspect.getsource(module):
                users.append(name)
        assert users == ["brand_kit_sync"]
        source = inspect.getsource(routers.brand_kit_sync)
        assert source.count("@router.") == 1
        assert "Depends(get_current_user)" not in source
        assert "Depends(get_service_or_user)" not in source
