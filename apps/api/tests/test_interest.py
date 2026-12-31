"""Tests for POST /v1/interest/: the person's number comes from the verified token."""

from __future__ import annotations

import time
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock, patch

import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from ceq_api.auth.janua import _jwks_breaker, janua_circuit
from ceq_api.models import FeatureInterest
from ceq_api.resilience import CircuitBreakerState

TEST_ISSUER = "https://auth.madfam.io"
TEST_AUDIENCE = "ceq-api"
PERSON_ID = "11111111-1111-4111-8111-111111111111"
OTHER_ID = "22222222-2222-4222-8222-222222222222"
EMAIL = "founder@studio.tld"


@pytest.fixture(scope="module")
def rsa_private_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def bearer(rsa_private_key) -> Callable[..., dict[str, str]]:
    """Authorization header with a signed token; keyword arguments replace claims."""
    pem = rsa_private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )

    def _make(**overrides) -> dict[str, str]:
        now = int(time.time())
        claims = {
            "sub": PERSON_ID,
            "email": EMAIL,
            "iss": TEST_ISSUER,
            "aud": TEST_AUDIENCE,
            "exp": now + 3600,
            "iat": now,
            "roles": ["user"],
            **overrides,
        }
        token = pyjwt.encode(claims, pem, algorithm="RS256", headers={"kid": "k1"})
        return {"Authorization": f"Bearer {token}"}

    return _make


@pytest.fixture(autouse=True)
def janua(rsa_private_key):
    """Real token verification against the key above, with no network."""

    def _reset() -> None:
        _jwks_breaker._failure_count = 0
        _jwks_breaker._is_open = False
        _jwks_breaker._last_failure_time = 0.0
        janua_circuit._state = CircuitBreakerState()

    jwks_client = MagicMock()
    jwks_client.get_signing_key.return_value = rsa_private_key.public_key()

    _reset()
    with (
        patch("ceq_api.auth.janua._get_jwks_client", return_value=jwks_client),
        patch(
            "ceq_api.auth.janua._validate_token_introspection",
            AsyncMock(return_value=None),
        ),
        patch("ceq_api.auth.janua.settings") as mock_settings,
    ):
        mock_settings.janua_enabled = True
        mock_settings.janua_jwks_url = f"{TEST_ISSUER}/.well-known/jwks.json"
        mock_settings.janua_issuer = TEST_ISSUER
        mock_settings.janua_audience = TEST_AUDIENCE
        mock_settings.service_principals_enabled = True
        yield
    _reset()


@pytest.fixture
def crm():
    """The CRM dispatch, recorded instead of sent."""
    with patch("ceq_api.routers.interest.dispatch_interest_to_crm", AsyncMock()) as sent:
        yield sent


def _body(**extra) -> dict[str, str]:
    return {"email": EMAIL, "feature_key": "early_access", **extra}


async def _stored_number(db_session) -> str | None:
    row = (await db_session.execute(select(FeatureInterest))).scalar_one()
    return row.janua_user_id


@pytest.mark.asyncio
@pytest.mark.parametrize("sent", [{}, {"janua_user_id": OTHER_ID}])
async def test_number_comes_from_the_token(
    async_client, db_session, crm, bearer, sent
) -> None:
    response = await async_client.post("/v1/interest/", json=_body(**sent), headers=bearer())

    assert response.status_code == 201
    assert await _stored_number(db_session) == PERSON_ID
    assert crm.await_args.args[0]["janua_user_id"] == PERSON_ID


@pytest.mark.asyncio
@pytest.mark.parametrize("number", [OTHER_ID, "x" * 200], ids=["number", "too-long"])
async def test_number_in_the_body_is_ignored_without_a_token(
    async_client, db_session, crm, number
) -> None:
    response = await async_client.post("/v1/interest/", json=_body(janua_user_id=number))

    assert response.status_code == 201
    assert await _stored_number(db_session) is None
    assert crm.await_args.args[0]["janua_user_id"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "claims",
    [
        {"exp": 1},
        {
            "sub": "service-account:batch",
            "token_use": "client_credentials",
            "actor_type": "service_account",
            "client_id": "batch",
            "scope": "ceq:render",
        },
    ],
    ids=["expired", "machine"],
)
async def test_token_without_a_verified_person_stores_no_number(
    async_client, db_session, crm, bearer, claims
) -> None:
    response = await async_client.post(
        "/v1/interest/", json=_body(janua_user_id=OTHER_ID), headers=bearer(**claims)
    )

    assert response.status_code == 201
    assert await _stored_number(db_session) is None
    assert crm.await_args.args[0]["janua_user_id"] is None


@pytest.mark.asyncio
async def test_repeat_fills_an_empty_number_only_from_a_token(
    async_client, db_session, crm, bearer
) -> None:
    await async_client.post("/v1/interest/", json=_body())

    repeat = await async_client.post("/v1/interest/", json=_body(janua_user_id=OTHER_ID))
    assert repeat.status_code == 200
    assert await _stored_number(db_session) is None

    signed_in = await async_client.post("/v1/interest/", json=_body(), headers=bearer())
    assert signed_in.status_code == 200
    assert await _stored_number(db_session) == PERSON_ID
