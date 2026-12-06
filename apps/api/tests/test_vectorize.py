"""/v1/vectorize: what it accepts, where it stores, what it queues, when it reuses.

The worker side (model, sanitizer) is covered in apps/workers/tests/test_vectorize.py.
"""

from __future__ import annotations

import hashlib
import io
import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import fakeredis.aioredis as fakeredis
import pytest
from PIL import Image

from ceq_api import vectorize as vectorize_module
from ceq_api import worker_lease
from ceq_api.auth.janua import JanuaUser, get_worker_principal, service_principal_id
from ceq_api.config import get_settings
from ceq_api.db.redis import get_redis
from ceq_api.job_kinds import JobKind, pending_key_for_kind
from ceq_api.models.job import Job
from ceq_api.productions import PRODUCTION_KINDS
from ceq_api.routers import vectorize as vectorize_router

settings = get_settings()
BUCKET = settings.r2_bucket
PENDING = "ceq:jobs:pending:vectorize"


def image_bytes(fmt: str = "PNG", size: tuple[int, int] = (64, 48), mode: str = "RGB") -> bytes:
    image = Image.new(mode, size, (200, 30, 30) if mode == "RGB" else None)
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return buffer.getvalue()


@pytest.fixture
async def redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield client
    await client.aclose()


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(vectorize_router.settings, "vectorize_enabled", True)


@pytest.fixture
def vec_app(app, redis, mock_storage):
    mock_storage.is_configured = True
    mock_storage.head_object = AsyncMock(return_value=False)
    mock_storage.put_object = AsyncMock(return_value="r2://ignored")
    app.dependency_overrides[get_redis] = lambda: redis
    return app


async def submit(client, data: bytes | None = None, filename="logo.png", **form):
    files = {"file": (filename, data if data is not None else image_bytes(), "image/png")}
    return await client.post(
        "/v1/vectorize", files=files, data={k: str(v) for k, v in form.items()}
    )


class TestSwitch:
    async def test_off_by_default_and_nothing_is_stored_or_queued(
        self, vec_app, async_client, redis, mock_storage
    ):
        assert settings.vectorize_enabled is False
        response = await submit(async_client)
        assert response.status_code == 503
        assert "not switched on" in response.json()["detail"]
        mock_storage.put_object.assert_not_awaited()
        assert await redis.llen(PENDING) == 0

    async def test_info_says_what_runs_and_whether_it_is_on(self, vec_app, async_client):
        body = (await async_client.get("/v1/vectorize/info")).json()
        assert body["enabled"] is False
        assert body["model_id"] == "baidu/Unlimited-SVG"
        assert len(body["model_revision"]) == 40
        assert body["preprocess"] == vectorize_module.PREPROCESS
        assert body["formats"] == ["image/png", "image/jpeg", "image/webp"]


@pytest.mark.usefixtures("enabled")
class TestSubmit:
    async def test_an_image_is_stored_once_and_a_job_is_queued(
        self, vec_app, async_client, redis, mock_storage, db_session, mock_user
    ):
        data = image_bytes()
        digest = hashlib.sha256(data).hexdigest()

        response = await submit(async_client, data)

        assert response.status_code == 202, response.text
        body = response.json()
        assert body["reused"] is False
        assert body["status"] == "queued"
        assert body["source_sha256"] == digest
        assert body["poll_url"] == f"/v1/jobs/{body['job_id']}"

        key = f"inputs/vectorize/{digest}.png"
        mock_storage.put_object.assert_awaited_once()
        put = mock_storage.put_object.await_args.kwargs
        assert put["key"] == key
        assert put["body"] == data
        assert put["content_type"] == "image/png"
        assert put["cache_control"] == "private, no-store"

        job = await db_session.get(Job, __import__("uuid").UUID(body["job_id"]))
        assert job.kind == "vectorize"
        assert job.workflow_id is None
        assert job.user_id == mock_user.id
        params = job.input_params
        assert params["source_uri"] == f"r2://{BUCKET}/{key}"
        assert params["model_revision"] == settings.vectorize_model_revision
        assert params["preprocess"] == vectorize_module.PREPROCESS
        assert params["temperature"] == 0.0
        assert params["max_new_tokens"] == settings.vectorize_default_max_new_tokens
        assert (params["source_width"], params["source_height"]) == (64, 48)

        # Only the vectorize list holds it: a ComfyUI worker never sees it.
        assert await redis.llen("ceq:jobs:pending") == 0
        queued = json.loads(await redis.rpop(PENDING))
        assert queued["id"] == body["job_id"]
        assert queued["kind"] == "vectorize"
        assert queued["input"]["params"] == params

    async def test_an_image_already_stored_is_not_written_again(
        self, vec_app, async_client, mock_storage
    ):
        mock_storage.head_object = AsyncMock(return_value=True)
        assert (await submit(async_client)).status_code == 202
        mock_storage.put_object.assert_not_awaited()

    @pytest.mark.parametrize(("fmt", "ext"), [("JPEG", "jpg"), ("WEBP", "webp")])
    async def test_jpeg_and_webp_keep_their_type(
        self, vec_app, async_client, mock_storage, fmt, ext
    ):
        response = await submit(async_client, image_bytes(fmt))
        assert response.status_code == 202, response.text
        assert mock_storage.put_object.await_args.kwargs["key"].endswith(f".{ext}")

    async def test_a_photo_may_ask_for_a_temperature_and_more_tokens(
        self, vec_app, async_client, redis
    ):
        response = await submit(async_client, temperature=0.6, max_new_tokens=20000)
        assert response.status_code == 202
        params = json.loads(await redis.rpop(PENDING))["input"]["params"]
        assert params["temperature"] == 0.6
        assert params["max_new_tokens"] == 20000


@pytest.mark.usefixtures("enabled")
class TestRefusals:
    async def test_not_an_image(self, vec_app, async_client, redis):
        response = await submit(async_client, b"<svg onload=alert(1)>", filename="x.png")
        assert response.status_code == 415
        assert await redis.llen(PENDING) == 0

    async def test_gif_is_not_accepted(self, vec_app, async_client):
        assert (await submit(async_client, image_bytes("GIF"))).status_code == 415

    async def test_empty_upload(self, vec_app, async_client):
        assert (await submit(async_client, b"")).status_code == 422

    async def test_too_small(self, vec_app, async_client):
        assert (await submit(async_client, image_bytes(size=(8, 64)))).status_code == 422

    async def test_too_many_pixels(self, vec_app, async_client, monkeypatch):
        monkeypatch.setattr(vectorize_router.settings, "vectorize_max_pixels", 1000)
        response = await submit(async_client, image_bytes(size=(64, 64)))
        assert response.status_code == 422
        assert "pixels" in response.json()["detail"]

    async def test_too_large_a_file(self, vec_app, async_client, monkeypatch, mock_storage):
        monkeypatch.setattr(vectorize_router.settings, "vectorize_max_upload_mb", 1)
        response = await submit(async_client, b"\x89PNG" + b"0" * (1024 * 1024 + 1))
        assert response.status_code == 413
        mock_storage.put_object.assert_not_awaited()

    async def test_truncated_png(self, vec_app, async_client):
        data = image_bytes(size=(128, 128))
        assert (await submit(async_client, data[: len(data) // 2])).status_code == 422

    async def test_token_ceiling(self, vec_app, async_client, monkeypatch):
        monkeypatch.setattr(vectorize_router.settings, "vectorize_max_new_tokens", 4000)
        response = await submit(async_client, max_new_tokens=5000)
        assert response.status_code == 422

    @pytest.mark.parametrize("temperature", [-0.1, 1.5])
    async def test_temperature_bounds(self, vec_app, async_client, temperature):
        response = await submit(async_client, temperature=temperature)
        assert response.status_code == 422

    async def test_without_storage_nothing_is_queued(
        self, vec_app, async_client, mock_storage, redis
    ):
        mock_storage.is_configured = False
        assert (await submit(async_client)).status_code == 503
        assert await redis.llen(PENDING) == 0

    async def test_a_queue_failure_fails_the_row_instead_of_orphaning_it(
        self, vec_app, async_client, monkeypatch, db_session
    ):
        async def broken(*_args, **_kwargs):
            raise ConnectionError("redis down")

        monkeypatch.setattr(vectorize_router, "enqueue_job", broken)
        response = await submit(async_client)
        assert response.status_code == 503
        jobs = (await db_session.execute(__import__("sqlalchemy").select(Job))).scalars().all()
        assert [j.status for j in jobs] == ["failed"]


@pytest.mark.usefixtures("enabled")
class TestReuse:
    async def test_the_same_greedy_request_returns_the_earlier_job(
        self, vec_app, async_client, redis
    ):
        first = await submit(async_client)
        second = await submit(async_client)

        assert first.status_code == 202
        assert second.status_code == 200
        assert second.json()["reused"] is True
        assert second.json()["job_id"] == first.json()["job_id"]
        assert await redis.llen(PENDING) == 1

    async def test_different_settings_are_a_new_run(self, vec_app, async_client, redis):
        await submit(async_client)
        other = await submit(async_client, max_new_tokens=4096)
        assert other.status_code == 202
        assert await redis.llen(PENDING) == 2

    async def test_sampling_is_never_reused(self, vec_app, async_client, redis):
        await submit(async_client, temperature=0.7)
        again = await submit(async_client, temperature=0.7)
        assert again.status_code == 202
        assert await redis.llen(PENDING) == 2

    async def test_a_failed_earlier_run_is_run_again(
        self, vec_app, async_client, redis, db_session
    ):
        first = (await submit(async_client)).json()
        job = await db_session.get(Job, __import__("uuid").UUID(first["job_id"]))
        job.status = "failed"
        await db_session.commit()

        again = await submit(async_client)
        assert again.status_code == 202
        assert again.json()["job_id"] != first["job_id"]

    async def test_another_callers_job_is_never_handed_out(
        self, vec_app, async_client, redis, db_session, mock_user
    ):
        stranger = Job(
            id=uuid4(),
            kind="vectorize",
            user_id=uuid4(),
            status="completed",
            input_params={},
            queued_at=datetime.now(UTC),
        )
        db_session.add(stranger)
        await db_session.commit()
        data = image_bytes()
        params = {
            "model_id": settings.vectorize_model_id,
            "model_revision": settings.vectorize_model_revision,
            "preprocess": vectorize_module.PREPROCESS,
            "source_sha256": hashlib.sha256(data).hexdigest(),
            "temperature": 0.0,
            "max_new_tokens": settings.vectorize_default_max_new_tokens,
        }
        key = vectorize_module.reuse_key(
            mock_user.principal_key, vectorize_module.reuse_digest(params)
        )
        await redis.set(key, str(stranger.id))

        response = await submit(async_client, data)
        assert response.status_code == 202
        assert response.json()["job_id"] != str(stranger.id)


class TestKind:
    def test_vectorize_has_its_own_list(self):
        assert pending_key_for_kind("vectorize") == PENDING

    def test_vectorize_is_not_a_production_step(self):
        assert JobKind.VECTORIZE.value not in PRODUCTION_KINDS

    def test_input_uri_rule(self):
        good = f"r2://{BUCKET}/inputs/vectorize/{'a' * 64}.png"
        assert vectorize_module.is_input_uri(good, BUCKET)
        for bad in (
            f"r2://{BUCKET}/inputs/vectorize/",
            f"r2://{BUCKET}/inputs/vectorize/../outputs/x.png",
            f"r2://{BUCKET}/inputs/vectorize/a/b.png",
            f"r2://{BUCKET}/outputs/x/take.mp4",
            f"r2://other/inputs/vectorize/{'a' * 64}.png",
        ):
            assert not vectorize_module.is_input_uri(bad, BUCKET), bad


# --- the worker's read grant --------------------------------------------------

WORKER = "vec-1"


@pytest.fixture
def worker_app(app, redis, mock_storage, monkeypatch):
    from ceq_api.routers import worker as worker_router

    async def principal():
        return JanuaUser(
            id=service_principal_id("ceq-vectorize-worker"),
            email="ceq-vectorize-worker@service.auth.madfam.io",
            client_id="ceq-vectorize-worker",
            scopes=frozenset({"ceq:worker"}),
            is_service_principal=True,
        )

    mock_storage.is_configured = True
    mock_storage.generate_download_url = AsyncMock(return_value="https://r2.example/signed")
    monkeypatch.setattr(worker_router, "get_redis", lambda: redis)
    monkeypatch.setattr(worker_router, "get_storage", AsyncMock(return_value=mock_storage))
    app.dependency_overrides[get_worker_principal] = principal
    return app


async def leased_vectorize_job(db, redis, source_uri: str) -> Job:
    job = Job(
        id=uuid4(),
        kind="vectorize",
        user_id=uuid4(),
        status="queued",
        input_params={"source_uri": source_uri},
        queued_at=datetime.now(UTC),
    )
    db.add(job)
    await db.flush()
    await redis.lpush(pending_key_for_kind("vectorize"), json.dumps({"id": str(job.id)}))
    await worker_lease.claim_next_job(
        redis,
        worker_id=WORKER,
        client_id="ceq-vectorize-worker",
        ttl_seconds=60,
        capabilities=["vectorize"],
    )
    return job


async def ask(client, job, uri):
    return await client.post(
        f"/v1/worker/jobs/{job.id}/download-url", json={"worker_id": WORKER, "storage_uri": uri}
    )


class TestWorkerReadGrant:
    async def test_the_worker_reads_the_upload_its_job_names(
        self, worker_app, async_client, db_session, redis, mock_storage
    ):
        uri = f"r2://{BUCKET}/inputs/vectorize/{'b' * 64}.png"
        job = await leased_vectorize_job(db_session, redis, uri)

        response = await ask(async_client, job, uri)

        assert response.status_code == 200
        mock_storage.generate_download_url.assert_awaited_once()
        assert mock_storage.generate_download_url.await_args.args[0] == uri

    async def test_any_other_object_is_a_404(
        self, worker_app, async_client, db_session, redis, mock_storage
    ):
        uri = f"r2://{BUCKET}/inputs/vectorize/{'b' * 64}.png"
        job = await leased_vectorize_job(db_session, redis, uri)
        for other in (
            f"r2://{BUCKET}/inputs/vectorize/{'c' * 64}.png",
            f"r2://{BUCKET}/outputs/{uuid4()}/take.mp4",
        ):
            assert (await ask(async_client, job, other)).status_code == 404
        mock_storage.generate_download_url.assert_not_awaited()

    async def test_a_source_outside_the_input_prefix_is_never_signed(
        self, worker_app, async_client, db_session, redis, mock_storage
    ):
        uri = f"r2://{BUCKET}/outputs/{uuid4()}/someone-elses.png"
        job = await leased_vectorize_job(db_session, redis, uri)
        assert (await ask(async_client, job, uri)).status_code == 404
        mock_storage.generate_download_url.assert_not_awaited()
