"""Vectorize: one raster image redrawn as an editable SVG.

The model is Baidu's Unlimited-SVG (MIT, code and weights), a DeepSeek-OCR
derivative that writes SVG source for an image. CEQ runs it as the
``vectorize`` job kind:

- The API (this module and ``routers/vectorize.py``) checks the upload, stores
  it once under a content-addressed key, and queues a job on
  ``ceq:jobs:pending:vectorize``.
- A worker that declared the ``vectorize`` capability leases the job over
  HTTPS, reads the image through a presigned URL, runs the pinned model and
  uploads a sanitized SVG (``apps/workers/src/ceq_worker/vectorize.py``).

CPU first: the worker runs on the cluster's CPU nodes, where a job takes
minutes, not seconds. The same worker uses a GPU when the machine has one, so
moving to GPUs later changes where it runs, not what it is.

This module holds the parts the API owns: what an acceptable upload is, where
it is stored, and when an identical request is answered with an earlier job.
"""

from __future__ import annotations

import hashlib
import io
import json
from dataclasses import dataclass
from typing import Any

from PIL import Image, UnidentifiedImageError

# Where uploaded images live. The worker's download grant is limited to this
# prefix and to the one key its job names.
INPUT_PREFIX = "inputs/vectorize/"

# How the worker prepares an image before the model sees it: EXIF orientation
# applied, transparency composited onto white, long edge scaled to 2048 and
# centred on a gray (127) 2048 x 2048 canvas, bicubic. The upstream examples do
# exactly this. A job carries the name; a worker that prepares images any
# other way refuses the job, so a reused result never mixes two preparations.
PREPROCESS = "pad-2048-gray127-bicubic-v1"

FORMATS: dict[str, tuple[str, str]] = {
    # Pillow format -> (content type, file extension)
    "PNG": ("image/png", "png"),
    "JPEG": ("image/jpeg", "jpg"),
    "WEBP": ("image/webp", "webp"),
}


class VectorizeInputError(ValueError):
    """The upload cannot be vectorized. ``status_code`` is the HTTP answer."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass(frozen=True)
class ImageFacts:
    """What the API learned about an upload without decoding its pixels."""

    sha256: str
    format: str
    content_type: str
    extension: str
    width: int
    height: int
    size_bytes: int


def inspect_image(data: bytes, settings: Any) -> ImageFacts:
    """Check an upload and describe it, or raise ``VectorizeInputError``.

    Pillow reads only the header here (and ``verify`` walks the PNG chunks); the
    pixels are decoded by the worker, not the API. Size limits are checked
    before ``verify`` so an oversized image is refused without further work.
    """
    if not data:
        raise VectorizeInputError(422, "The upload is empty.")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image_format = (image.format or "").upper()
            width, height = image.size
            frames = int(getattr(image, "n_frames", 1) or 1)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise VectorizeInputError(
            415, "That file is not an image this route reads (PNG, JPEG or WebP)."
        ) from None

    if image_format not in FORMATS:
        raise VectorizeInputError(
            415, f"{image_format or 'This'} format is not accepted; send PNG, JPEG or WebP."
        )
    if frames > 1:
        raise VectorizeInputError(422, "Animated images are not accepted; send one frame.")
    low, high = settings.vectorize_min_side_px, settings.vectorize_max_side_px
    if min(width, height) < low or max(width, height) > high:
        raise VectorizeInputError(
            422, f"Each side must be between {low} and {high} pixels; this image is {width}x{height}."
        )
    if width * height > settings.vectorize_max_pixels:
        raise VectorizeInputError(
            422,
            f"The image has {width * height} pixels; the limit is {settings.vectorize_max_pixels}.",
        )
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
    except Exception:  # noqa: BLE001 - Pillow raises many types for a broken file
        raise VectorizeInputError(422, "The image is damaged or truncated.") from None

    content_type, extension = FORMATS[image_format]
    return ImageFacts(
        sha256=hashlib.sha256(data).hexdigest(),
        format=image_format,
        content_type=content_type,
        extension=extension,
        width=width,
        height=height,
        size_bytes=len(data),
    )


def input_key(facts: ImageFacts) -> str:
    """Storage key of an upload: its own digest, so one image is stored once."""
    return f"{INPUT_PREFIX}{facts.sha256}.{facts.extension}"


def is_input_uri(storage_uri: str, bucket: str) -> bool:
    """Whether ``storage_uri`` names a stored vectorize upload in ``bucket``."""
    prefix = f"r2://{bucket}/{INPUT_PREFIX}"
    rest = storage_uri[len(prefix):] if storage_uri.startswith(prefix) else ""
    return bool(rest) and "/" not in rest and ".." not in rest


def reuse_digest(params: dict[str, Any]) -> str:
    """Digest of everything that decides the SVG a greedy run writes."""
    decisive = {
        name: params[name]
        for name in (
            "model_id",
            "model_revision",
            "preprocess",
            "source_sha256",
            "temperature",
            "max_new_tokens",
        )
    }
    serialized = json.dumps(decisive, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def reuse_key(principal_key: str, digest: str) -> str:
    """Redis key that remembers the job one caller ran for one digest."""
    return f"ceq:vectorize:reuse:{principal_key}:{digest}"
