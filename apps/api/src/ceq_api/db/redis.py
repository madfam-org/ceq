"""Redis connection management for job queue."""

from typing import Any

import redis.asyncio as redis

from ceq_api.config import get_settings

settings = get_settings()

# Global Redis client
_redis: redis.Redis | None = None


async def init_redis() -> None:
    """
    Initialize Redis connection.

    Called during application startup.
    """
    global _redis

    _redis = redis.from_url(
        str(settings.redis_url),
        decode_responses=True,
    )

    # Test connection
    await _redis.ping()
    # Extract host:port from URL for logging
    redis_url = str(settings.redis_url)
    host_part = redis_url.split("@")[1].split("/")[0] if "@" in redis_url else redis_url.split("://")[1].split("/")[0]
    print(f"   Redis connected: {host_part}")


async def close_redis() -> None:
    """
    Close Redis connection.

    Called during application shutdown.
    """
    global _redis

    if _redis is not None:
        await _redis.close()
        _redis = None
        print("   Redis connection closed")


def get_redis() -> redis.Redis:
    """
    Get the Redis client.

    Used as a FastAPI dependency:

        @router.post("/jobs")
        async def create_job(redis: Redis = Depends(get_redis)):
            ...
    """
    if _redis is None:
        raise RuntimeError("Redis not initialized. Call init_redis() first.")
    return _redis


async def enqueue_job(job_data: dict[str, Any], client: Any | None = None) -> None:
    """
    Add a job to the pending list of its kind.

    Jobs are stored as JSON in a Redis list. The list is chosen from the
    payload's ``kind`` (see ``ceq_api.job_kinds``): ``comfy``, and any payload
    without a kind, goes to ``ceq:jobs:pending`` exactly as before; every other
    kind goes to its own list so only a worker that declared that capability
    can claim it. An unknown kind raises ``ValueError`` rather than being
    queued where nothing would ever run it.

    ``client`` is the Redis client to write to; omitted, the shared one. A
    route that receives its client as a dependency passes it here.
    """
    import json

    from ceq_api.job_kinds import DEFAULT_JOB_KIND, pending_key_for_kind

    target = client if client is not None else _redis
    if target is None:
        raise RuntimeError("Redis not initialized")

    pending_key = pending_key_for_kind(job_data.get("kind") or DEFAULT_JOB_KIND)
    await target.lpush(pending_key, json.dumps(job_data))


async def publish_job_update(job_id: str, update: dict[str, Any]) -> None:
    """
    Publish a job status update for WebSocket relay.
    """
    import json

    if _redis is None:
        raise RuntimeError("Redis not initialized")

    await _redis.publish(f"ceq:job:{job_id}:status", json.dumps(update))


async def get_job_status(job_id: str) -> dict[str, Any] | None:
    """
    Get current job status from Redis.
    """
    if _redis is None:
        raise RuntimeError("Redis not initialized")

    data = await _redis.hgetall(f"ceq:job:{job_id}")
    return dict(data) if data else None
