"""Records of renders: what was rendered, from what, by which template version, when, and where the object is.

WHY THIS EXISTS
===============
The render API is stateless: `POST /v1/render/*` hashes its input, renders, stores the object under that hash and
keeps nothing else. That is right for a caller that caches the URL on its own record. It is not enough where the
render ITSELF has to be answerable for: a brand's link-preview cards (MADFAM's RFC 0110, ruling DL-5) need a record
per render that says what each was made from, and a way to list a tenant's cards and tell which are current.

WHERE THE RECORD LIVES
======================
In R2, beside the rendered object. No table and no migration: the object store is already where a render lives and
is already content-addressed, so the record is written the same way.

    render-records/{tenant}/{template}/{subject}/{hash}.json    one per render, written once, never changed
    render-records/{tenant}/{template}/{subject}/current.json   which hash that subject's render is now

`hash` is the render's own content address (`render_hash`: template, template version and data). `subject` is the
caller's name for what is rendered (a card's slug). `tenant` comes from the caller's token, never from the request.
The record holds the input itself, so a render can be traced to exactly what it was made from and made again.

WHAT «CURRENT» MEANS
====================
`current.json` is the one thing here that changes: it is set to the hash of the latest render asked for a subject.
A subject's other records are its history. A current render is also up to date only while the template version it
was made with is the version now registered: `list` says both, since a template bumped after a render leaves the
pointer in place and the picture stale.

WHAT THIS IS NOT
================
A database: there is no query but «this tenant's subjects for this template», and a list reads one small object per
subject. That is right for tens or hundreds of cards. A tenant with many thousands of recorded renders needs a table.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

from ceq_api.storage import StorageClient

PREFIX = "render-records"
RECORD_VERSION = 1
SUBJECT = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_JSON = "application/json"


def canonical(value: Any) -> bytes:
    """A value as JSON with sorted keys and no spaces: the form that is hashed and stored."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class RenderRecords:
    """Reads and writes render records in R2."""

    def __init__(self, storage: StorageClient, prefix: str = PREFIX) -> None:
        self._storage = storage
        self._prefix = prefix.rstrip("/")

    def _subject(self, tenant: str, template: str, subject: str) -> str:
        if not SUBJECT.match(subject):
            raise ValueError(
                "subject must be a slug: lower-case letters, digits and hyphens, at most 63 characters"
            )
        return f"{self._prefix}/{tenant}/{template}/{subject}"

    def record_key(self, tenant: str, template: str, subject: str, digest: str) -> str:
        return f"{self._subject(tenant, template, subject)}/{digest}.json"

    def current_key(self, tenant: str, template: str, subject: str) -> str:
        return f"{self._subject(tenant, template, subject)}/current.json"

    async def get(
        self, tenant: str, template: str, subject: str, digest: str
    ) -> dict[str, Any] | None:
        body = await self._storage.get_object(self.record_key(tenant, template, subject, digest))
        return json.loads(body) if body is not None else None

    async def write(
        self,
        *,
        tenant: str,
        template: str,
        template_version: str,
        subject: str,
        digest: str,
        data: dict[str, Any],
        storage_uri: str,
        content_type: str,
        rendered: bytes,
        rendered_by: str,
        source: str | None = None,
        made_with: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Write the record of one render. A record is written once: an existing one is returned unchanged."""
        existing = await self.get(tenant, template, subject, digest)
        if existing is not None:
            return existing
        record = {
            "record_version": RECORD_VERSION,
            "tenant": tenant,
            "template": template,
            "template_version": template_version,
            "subject": subject,
            "hash": digest,
            "data_sha256": sha256(canonical(data)),
            "data": data,
            "object": {
                "storage_uri": storage_uri,
                "content_type": content_type,
                "sha256": sha256(rendered),
                "bytes": len(rendered),
            },
            "made_with": made_with or {},
            "source": source,
            "rendered_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "rendered_by": rendered_by,
        }
        await self._storage.put_object(
            key=self.record_key(tenant, template, subject, digest),
            body=canonical(record),
            content_type=_JSON,
            cache_control="private, max-age=31536000, immutable",
        )
        return record

    async def set_current(self, record: dict[str, Any], set_by: str) -> dict[str, Any]:
        """Point the subject at `record`. An unchanged pointer is left as it is, with the day it was set."""
        tenant, template, subject = record["tenant"], record["template"], record["subject"]
        key = self.current_key(tenant, template, subject)
        body = await self._storage.get_object(key)
        pointer: dict[str, Any] | None = json.loads(body) if body is not None else None
        if pointer is not None and pointer.get("hash") == record["hash"]:
            return pointer
        pointer = {
            "hash": record["hash"],
            "template_version": record["template_version"],
            "storage_uri": record["object"]["storage_uri"],
            "object_sha256": record["object"]["sha256"],
            "rendered_at": record["rendered_at"],
            "source": record.get("source"),
            "set_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "set_by": set_by,
            "replaced": pointer.get("hash") if pointer else None,
        }
        await self._storage.put_object(
            key=key, body=canonical(pointer), content_type=_JSON, cache_control="no-store"
        )
        return pointer

    async def list(self, tenant: str, template: str) -> list[dict[str, Any]]:
        """Every subject this tenant has a recorded render of for `template`: its current render and its history."""
        base = f"{self._prefix}/{tenant}/{template}/"
        subjects: dict[str, list[str]] = {}
        for key in await self._storage.list_keys(base):
            subject, _, name = key[len(base) :].partition("/")
            if not name.endswith(".json") or "/" in name:
                continue
            hashes = subjects.setdefault(subject, [])
            if name != "current.json":
                hashes.append(name[: -len(".json")])
        rows = []
        for subject in sorted(subjects):
            body = await self._storage.get_object(self.current_key(tenant, template, subject))
            pointer = json.loads(body) if body is not None else None
            current = pointer.get("hash") if pointer else None
            rows.append(
                {
                    "subject": subject,
                    "current": pointer,
                    "superseded": sorted(
                        digest for digest in subjects[subject] if digest != current
                    ),
                }
            )
        return rows
