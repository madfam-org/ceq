"""Vectorize worker: leases ``vectorize`` jobs and redraws each image as an SVG.

The model is Baidu's Unlimited-SVG (MIT), pinned to one revision. The worker
runs on the cluster's CPU nodes first; on a machine with a GPU the same code
uses it. One job at a time: a CPU run takes minutes and uses every thread it is
given.

For each job it:

1. checks the parameters (a closed set) and refuses a job made for another
   model revision or another image preparation;
2. reads the upload through a presigned URL the API grants for this job alone,
   and checks its SHA-256 against the job;
3. prepares the image the way the upstream examples do (EXIF orientation,
   transparency onto white, padded to 2048 x 2048 on gray);
4. runs the model in a thread, heartbeating the lease meanwhile; a cancel or
   the time limit stops it at the next token;
5. sanitizes the SVG (``ceq_worker.svg``) and uploads it through a presigned
   URL. The job's metadata records the timings and token counts, so every run
   is also a measurement of this machine.

Commands::

    python -m ceq_worker.vectorize                 # lease and run jobs
    python -m ceq_worker.vectorize self-test       # load, draw one test image, report
    python -m ceq_worker.vectorize bench IMAGE     # one image, timings as JSON

The worker holds one credential (the worker token); no storage keys, no Redis.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import re
import shutil
import signal
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal, Protocol

from PIL import Image, ImageDraw, ImageOps
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ceq_worker.config import get_settings
from ceq_worker.lease import ArtifactTooLargeError, LeaseConsumer
from ceq_worker.svg import SvgRejectedError, extract_svg, sanitize_svg

settings = get_settings()

KIND = "vectorize"
# Must equal ceq_api.vectorize.PREPROCESS. A job names the preparation it was
# accepted for; any other is refused rather than run differently.
PREPROCESS = "pad-2048-gray127-bicubic-v1"
CANVAS = 2048
PAD_COLOR = (127, 127, 127)
SVG_CONTENT_TYPE = "image/svg+xml"
_JOB_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
MAX_SOURCE_PIXELS = 64_000_000

Upload = Callable[[str, Path, str], Awaitable[dict[str, Any]]]
Download = Callable[[str, str, Path], Awaitable[Path]]
JobHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


class JobRefusedError(Exception):
    """The job cannot run here, and running it again would not change that."""


class VectorizeParams(BaseModel):
    """The parameters the API stamps on a vectorize job. Nothing else is accepted."""

    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1, max_length=200)
    model_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    preprocess: str = Field(min_length=1, max_length=100)
    source_uri: str = Field(min_length=1, max_length=2048)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_content_type: Literal["image/png", "image/jpeg", "image/webp"]
    source_width: int = Field(ge=1)
    source_height: int = Field(ge=1)
    temperature: float = Field(ge=0.0, le=1.0)
    max_new_tokens: int = Field(ge=256, le=30000)


class Engine(Protocol):
    """What the handler needs from the model (``vectorize_engine.UnlimitedSVGEngine``)."""

    model_id: str
    revision: str

    def generate(
        self,
        image: Image.Image,
        *,
        temperature: float,
        max_new_tokens: int,
        stop: threading.Event,
        deadline: float,
    ) -> Any: ...

    def describe(self) -> dict[str, Any]: ...


# --- image preparation -------------------------------------------------------


def flatten_alpha(image: Image.Image) -> Image.Image:
    """Composite transparent pixels onto white so they do not turn black."""
    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return image.convert("RGB")
    rgba = image.convert("RGBA")
    white = Image.new("RGB", rgba.size, (255, 255, 255))
    white.paste(rgba, mask=rgba.getchannel("A"))
    return white


def prepare_image(path: Path) -> Image.Image:
    """The image as the model expects it: upright, opaque, 2048 x 2048, padded gray."""
    with Image.open(path) as image:
        if image.width * image.height > MAX_SOURCE_PIXELS:
            raise JobRefusedError("the image has more pixels than this worker reads")
        upright = ImageOps.exif_transpose(image)
        return ImageOps.pad(
            flatten_alpha(upright),
            (CANVAS, CANVAS),
            method=Image.Resampling.BICUBIC,
            color=PAD_COLOR,
        )


def self_test_image() -> Image.Image:
    """A small drawing with flat shapes: quick to vectorize, easy to check."""
    image = Image.new("RGB", (512, 512), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.ellipse((64, 64, 224, 224), fill=(20, 20, 20))
    draw.rectangle((288, 80, 448, 208), fill=(220, 40, 40))
    draw.polygon([(256, 300), (400, 460), (112, 460)], outline=(30, 60, 200), width=12)
    return ImageOps.pad(image, (CANVAS, CANVAS), method=Image.Resampling.BICUBIC, color=PAD_COLOR)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


# --- the job handler ---------------------------------------------------------


def _unfinished_message(finish: str, max_new_tokens: int) -> str:
    if finish == "length":
        return (
            f"The SVG was not finished within {max_new_tokens} tokens. Ask for more "
            "tokens; for a photo, a temperature of 0.5-0.8 avoids repeating loops."
        )
    if finish == "timeout":
        return (
            f"The run passed this worker's {settings.vectorize_job_timeout_seconds}s limit "
            "before the SVG was finished."
        )
    return "The model wrote no complete SVG for this image."


def make_handler(engine: Engine, upload: Upload, download: Download) -> JobHandler:
    """The lease consumer's handler for ``vectorize`` jobs."""

    async def handler(event: dict[str, Any]) -> dict[str, Any]:
        started = time.time()
        job_id = str(event.get("id", ""))
        metadata: dict[str, Any] = {
            "kind": KIND,
            "model_id": engine.model_id,
            "model_revision": engine.revision,
            "preprocess": PREPROCESS,
        }

        def failed(error: str, *, retryable: bool) -> dict[str, Any]:
            return {
                "success": False,
                "error": error[:4000],
                "retryable": retryable,
                "execution_time": time.time() - started,
                "metadata": metadata,
            }

        if not _JOB_ID.fullmatch(job_id):
            return failed("the job has no usable id", retryable=False)

        work = Path(settings.vectorize_work_dir) / job_id.lower()
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True, exist_ok=True)
        stop = threading.Event()
        try:
            if event.get("kind") != KIND:
                raise JobRefusedError(f"this worker runs only {KIND!r} jobs")
            body = event.get("input")
            raw = body.get("params") if isinstance(body, dict) else None
            if not isinstance(raw, dict):
                raise JobRefusedError("the job's parameters are not in the expected shape")
            params = VectorizeParams.model_validate(raw)
            if params.model_id != engine.model_id or params.model_revision != engine.revision:
                raise JobRefusedError(
                    f"the job was made for {params.model_id}@{params.model_revision[:12]}; "
                    f"this worker runs {engine.model_id}@{engine.revision[:12]}"
                )
            if params.preprocess != PREPROCESS:
                raise JobRefusedError(f"this worker prepares images as {PREPROCESS!r} only")

            source = await download(job_id, params.source_uri, work / "source")
            if _sha256(source) != params.source_sha256:
                raise JobRefusedError("the stored image is not the one the job was made for")
            image = await asyncio.to_thread(prepare_image, source)

            deadline = time.monotonic() + settings.vectorize_job_timeout_seconds
            generation = await asyncio.to_thread(
                engine.generate,
                image,
                temperature=params.temperature,
                max_new_tokens=params.max_new_tokens,
                stop=stop,
                deadline=deadline,
            )
            metadata["generation"] = generation.as_metadata()
            metadata["runtime"] = engine.describe()
            if generation.finish == "stopped":
                return {
                    "success": False,
                    "cancelled": True,
                    "error": "Job cancelled",
                    "execution_time": time.time() - started,
                    "metadata": metadata,
                }

            svg_text = extract_svg(generation.text)
            if svg_text is None:
                raise JobRefusedError(_unfinished_message(generation.finish, params.max_new_tokens))
            cleaned, report, (width, height) = sanitize_svg(
                svg_text, max_bytes=settings.vectorize_max_svg_bytes
            )
            metadata["sanitizer"] = report.as_metadata()

            out_path = work / "vectorized.svg"
            out_path.write_text(cleaned, encoding="utf-8")
            output = await upload(job_id, out_path, SVG_CONTENT_TYPE)
            output["width"] = width
            output["height"] = height
            output["metadata"] = {
                "model": f"{engine.model_id}@{engine.revision}",
                "source_sha256": params.source_sha256,
                "temperature": params.temperature,
                "new_tokens": generation.new_tokens,
            }
            return {
                "success": True,
                "outputs": [output],
                "execution_time": time.time() - started,
                "metadata": metadata,
            }
        except asyncio.CancelledError:
            # The lease consumer cancels this task on a user cancel or a lost
            # lease. The model thread keeps running until it sees the flag.
            stop.set()
            return {
                "success": False,
                "cancelled": True,
                "error": "Job cancelled",
                "execution_time": time.time() - started,
                "metadata": metadata,
            }
        except (JobRefusedError, ValidationError, ArtifactTooLargeError, SvgRejectedError) as exc:
            return failed(str(exc), retryable=False)
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            return failed(f"malformed job data: {type(exc).__name__}", retryable=False)
        except Exception as exc:  # noqa: BLE001 - reported, and worth another try
            return failed(str(exc), retryable=True)
        finally:
            stop.set()
            shutil.rmtree(work, ignore_errors=True)

    return handler


# --- engine, self-test, entry points ----------------------------------------


def load_engine() -> Any:
    """Build and load the model engine (downloads the weights on first start)."""
    from ceq_worker.vectorize_engine import UnlimitedSVGEngine

    engine = UnlimitedSVGEngine(
        model_id=settings.vectorize_model_id,
        revision=settings.vectorize_model_revision,
        cache_dir=settings.vectorize_cache_dir,
        device=settings.vectorize_device,
        dtype=settings.vectorize_dtype,
        threads=settings.vectorize_threads,
    )
    engine.load()
    return engine


def run_once(
    engine: Engine, image: Image.Image, *, temperature: float, max_new_tokens: int
) -> tuple[dict[str, Any], str | None]:
    """One image through the model and the sanitizer: a report and the SVG, if any."""
    started = time.monotonic()
    generation = engine.generate(
        image,
        temperature=temperature,
        max_new_tokens=max_new_tokens,
        stop=threading.Event(),
        deadline=time.monotonic() + settings.vectorize_job_timeout_seconds,
    )
    report: dict[str, Any] = {
        "model": f"{engine.model_id}@{engine.revision}",
        "runtime": engine.describe(),
        "generation": generation.as_metadata(),
        "seconds": round(time.monotonic() - started, 2),
    }
    svg_text = extract_svg(generation.text)
    if svg_text is None:
        report["error"] = _unfinished_message(generation.finish, max_new_tokens)
        return report, None
    try:
        cleaned, sanitized, size = sanitize_svg(svg_text, max_bytes=settings.vectorize_max_svg_bytes)
    except SvgRejectedError as exc:
        report["error"] = str(exc)
        return report, None
    report["svg_bytes"] = len(cleaned.encode("utf-8"))
    report["svg_size"] = list(size)
    report["sanitizer"] = sanitized.as_metadata()
    return report, cleaned


def self_test(engine: Engine) -> dict[str, Any]:
    """Draw the test image; raise unless a valid SVG comes back."""
    report, svg = run_once(
        engine,
        self_test_image(),
        temperature=0.0,
        max_new_tokens=settings.vectorize_self_test_max_new_tokens,
    )
    print(f"🧪 Vectorize self-test: {json.dumps(report)}")
    if svg is None:
        raise RuntimeError(f"vectorize self-test failed: {report.get('error')}")
    return report


async def serve() -> None:
    """Load the model, prove it, then lease ``vectorize`` jobs until stopped."""
    if not settings.lease_mode_enabled:
        raise SystemExit(
            "The vectorize worker runs in lease mode only: set CEQ_LEASE_URL, "
            "CEQ_WORKER_CLIENT_ID and CEQ_WORKER_CLIENT_SECRET."
        )
    Path(settings.vectorize_work_dir).mkdir(parents=True, exist_ok=True)
    engine = await asyncio.to_thread(load_engine)
    if settings.vectorize_self_test:
        await asyncio.to_thread(self_test, engine)

    async def upload(job_id: str, path: Path, content_type: str) -> dict[str, Any]:
        return await consumer.upload_artifact(job_id, path, content_type=content_type)

    async def download(job_id: str, storage_uri: str, dest: Path) -> Path:
        return await consumer.download_input(job_id, storage_uri, dest)

    consumer = LeaseConsumer(handler=make_handler(engine, upload, download), capabilities=[KIND])
    await consumer.initialize()
    print(f"🖋️ Vectorize worker: {engine.model_id}@{engine.revision[:12]} on {engine.describe()}")

    loop = asyncio.get_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, lambda: asyncio.create_task(consumer.stop()))
    try:
        await consumer.run()
    finally:
        await consumer.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ceq_worker.vectorize")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("self-test", help="load the model and vectorize a built-in test image")
    bench = commands.add_parser("bench", help="vectorize one image and print timings as JSON")
    bench.add_argument("image", type=Path)
    bench.add_argument("--temperature", type=float, default=0.0)
    bench.add_argument("--max-new-tokens", type=int, default=12000)
    bench.add_argument("--out", type=Path, default=Path("vectorized.svg"))
    args = parser.parse_args(argv)

    if args.command is None:
        asyncio.run(serve())
        return 0
    engine = load_engine()
    if args.command == "self-test":
        self_test(engine)
        return 0
    started = time.monotonic()
    image = prepare_image(args.image)
    prepared = time.monotonic() - started
    report, svg = run_once(
        engine, image, temperature=args.temperature, max_new_tokens=args.max_new_tokens
    )
    report["prepare_seconds"] = round(prepared, 2)
    if svg is not None:
        args.out.write_text(svg, encoding="utf-8")
        report["out"] = str(args.out)
    print(json.dumps(report, indent=2))
    return 0 if svg is not None else 1


if __name__ == "__main__":
    sys.exit(main())
