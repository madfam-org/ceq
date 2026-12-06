"""Vectorize worker: the SVG sanitizer, image preparation and the job handler.

None of this needs torch or the model. The handler runs against a fake engine
that returns whatever text a test gives it, so the tests cover what the worker
does with model output, not what the model writes.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from ceq_worker import vectorize
from ceq_worker.svg import SvgRejectedError, extract_svg, sanitize_svg
from ceq_worker.vectorize_engine import (
    CUDA_MASK_LINE,
    DEVICE_MASK_LINE,
    MODELING_SHA256,
    Generation,
    ModelSetupError,
    patch_modeling_source,
    prepare_model_dir,
)

REVISION = "b639846504cd82058351bd2db65da17c4a848b6c"
JOB_ID = "0b6f1c2e-6a52-4c8e-9a0d-3f1e2d4c5b6a"
LIMIT = 1024 * 1024


def clean(svg: str, *, max_bytes: int = LIMIT):
    return sanitize_svg(svg, max_bytes=max_bytes)


# --- extract_svg --------------------------------------------------------------


def test_extract_svg_finds_the_first_complete_block() -> None:
    text = 'Here it is: <svg viewBox="0 0 4 4"><path d="M0 0"/></svg> and <svg></svg>'
    assert extract_svg(text) == '<svg viewBox="0 0 4 4"><path d="M0 0"/></svg>'


def test_extract_svg_ignores_case_and_spans_lines() -> None:
    assert extract_svg("<SVG>\n<rect/>\n</SVG>") == "<SVG>\n<rect/>\n</SVG>"


def test_extract_svg_is_none_for_a_run_cut_off_before_the_closing_tag() -> None:
    assert extract_svg('<svg viewBox="0 0 4 4"><path d="M0 0') is None
    assert extract_svg("") is None


# --- sanitize_svg -------------------------------------------------------------


def test_sanitizer_keeps_the_drawing() -> None:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 80">'
        '<defs><linearGradient id="g"><stop offset="0" stop-color="#f00"/></linearGradient></defs>'
        '<rect width="120" height="80" fill="url(#g)"/>'
        '<path d="M10 10 L50 50" stroke="#000" stroke-width="2"/>'
        '<use href="#g"/>'
        "</svg>"
    )
    cleaned, report, size = clean(svg)
    assert size == (120, 80)
    assert 'fill="url(#g)"' in cleaned
    assert 'd="M10 10 L50 50"' in cleaned
    assert 'href="#g"' in cleaned
    assert report.as_metadata() == {
        "removed_elements": {},
        "removed_attributes": {},
        "removed_styles": 0,
    }


@pytest.mark.parametrize(
    ("svg", "gone", "element"),
    [
        ("<svg><script>alert(1)</script><rect/></svg>", "alert", "script"),
        (
            "<svg><foreignObject><div>hi</div></foreignObject><rect/></svg>",
            "hi",
            "foreignObject",
        ),
        ('<svg><a href="https://example.com"><rect/></a></svg>', "example.com", "a"),
        ('<svg><image href="https://example.com/x.png"/></svg>', "example.com", "image"),
        ('<svg><set attributeName="href" to="javascript:alert(1)"/></svg>', "javascript", "set"),
        ('<svg><animate attributeName="x" values="0;1"/></svg>', "animate", "animate"),
    ],
)
def test_sanitizer_removes_elements_that_run_link_or_load(svg: str, gone: str, element: str) -> None:
    cleaned, report, _ = clean(svg)
    assert gone not in cleaned
    assert report.removed_elements[element] == 1


@pytest.mark.parametrize(
    ("attribute", "value"),
    [
        ("onload", "alert(1)"),
        ("onclick", "alert(1)"),
        ("fill", "url(https://example.com/paint.svg#p)"),
        ("style", "fill: url(https://example.com/x)"),
        ("style", "background: url(javascript:alert(1))"),
        ("filter", "url(data:image/svg+xml;base64,AAAA)"),
        ("style", "fill: expression(alert(1))"),
        ("style", "fill: \\75rl(x)"),
    ],
)
def test_sanitizer_removes_attributes_that_run_or_load(attribute: str, value: str) -> None:
    cleaned, report, _ = clean(f'<svg><rect {attribute}="{value}" width="4"/></svg>')
    assert f" {attribute}=" not in cleaned
    assert report.removed_attributes[attribute] == 1
    assert 'width="4"' in cleaned


def test_sanitizer_allows_only_in_document_links() -> None:
    svg = (
        '<svg xmlns:xlink="http://www.w3.org/1999/xlink">'
        '<use xlink:href="#shape"/><use href="https://example.com/s.svg#a"/>'
        '<use xlink:href=" javascript:alert(1)"/></svg>'
    )
    cleaned, report, _ = clean(svg)
    assert "#shape" in cleaned
    assert "example.com" not in cleaned
    assert "javascript" not in cleaned
    assert report.removed_attributes["href"] == 2


def test_sanitizer_drops_an_xml_attribute_other_than_space() -> None:
    svg = '<svg><text xml:space="preserve" xml:base="https://example.com/">hi</text></svg>'
    cleaned, report, _ = clean(svg)
    assert 'xml:space="preserve"' in cleaned
    assert "example.com" not in cleaned
    assert report.removed_attributes["base"] == 1


def test_sanitizer_keeps_a_style_element_only_when_it_loads_nothing() -> None:
    kept, report, _ = clean("<svg><style>.a { fill: url(#g); }</style><rect class='a'/></svg>")
    assert "fill: url(#g)" in kept
    assert report.removed_styles == 0

    for style in (
        "@import url(https://example.com/x.css);",
        ".a { fill: url(https://example.com/x) }",
        ".a { background: url('javascript:alert(1)') }",
    ):
        cleaned, report, _ = clean(f"<svg><style>{style}</style><rect/></svg>")
        assert "example.com" not in cleaned and "javascript" not in cleaned
        assert report.removed_styles == 1


def test_sanitizer_removes_comments_and_processing_instructions() -> None:
    cleaned, _, _ = clean("<svg><!-- a note --><?php echo 1; ?><rect/></svg>")
    assert "a note" not in cleaned
    assert "php" not in cleaned


def test_sanitizer_puts_an_unnamespaced_document_in_the_svg_namespace() -> None:
    cleaned, _, _ = clean('<svg viewBox="0 0 4 4"><g><path d="M0 0"/></g></svg>')
    assert cleaned.startswith('<svg xmlns="http://www.w3.org/2000/svg"')
    assert "<g><path " in cleaned
    assert "ns0" not in cleaned


def test_sanitizer_removes_elements_from_other_namespaces() -> None:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:h="http://www.w3.org/1999/xhtml">'
        "<h:iframe>x</h:iframe><rect/></svg>"
    )
    cleaned, report, _ = clean(svg)
    assert "iframe" not in cleaned
    assert report.removed_elements["iframe"] == 1


@pytest.mark.parametrize(
    "svg",
    [
        '<!DOCTYPE svg [<!ENTITY e "x">]><svg>&e;</svg>',
        '<!DOCTYPE svg SYSTEM "file:///etc/passwd"><svg/>',
        "<svg><rect></svg>",
        "not xml at all",
        "<html><body/></html>",
    ],
)
def test_sanitizer_rejects_what_is_not_a_plain_svg_document(svg: str) -> None:
    with pytest.raises(SvgRejectedError):
        clean(svg)


def test_sanitizer_enforces_the_size_limit() -> None:
    svg = "<svg>" + '<rect width="1"/>' * 200 + "</svg>"
    with pytest.raises(SvgRejectedError, match="over 512 bytes"):
        clean(svg, max_bytes=512)


@pytest.mark.parametrize(
    ("attributes", "size"),
    [
        ('viewBox="0 0 640 480" width="10" height="10"', (640, 480)),
        ('viewBox="0,0,32.4,16.6"', (32, 17)),
        ('width="300px" height="150"', (300, 150)),
        ('width="50%" height="2em"', (None, None)),
        ('viewBox="0 0 0 10" width="8" height="9"', (8, 9)),
    ],
)
def test_declared_size(attributes: str, size: tuple[int | None, int | None]) -> None:
    assert clean(f"<svg {attributes}/>")[2] == size


# --- image preparation --------------------------------------------------------


def _png(path: Path, image: Image.Image, **save: Any) -> Path:
    image.save(path, format="PNG", **save)
    return path


def test_prepare_image_pads_to_the_square_canvas_on_gray(tmp_path: Path) -> None:
    source = _png(tmp_path / "wide.png", Image.new("RGB", (400, 100), (10, 200, 30)))
    prepared = vectorize.prepare_image(source)
    assert prepared.size == (2048, 2048)
    assert prepared.mode == "RGB"
    assert prepared.getpixel((1024, 5)) == vectorize.PAD_COLOR
    assert prepared.getpixel((1024, 1024)) == (10, 200, 30)


def test_prepare_image_puts_transparency_on_white(tmp_path: Path) -> None:
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    image.paste((200, 0, 0, 255), (0, 0, 32, 64))
    prepared = vectorize.prepare_image(_png(tmp_path / "alpha.png", image))
    assert prepared.getpixel((256, 1024)) == (200, 0, 0)
    assert prepared.getpixel((1800, 1024)) == (255, 255, 255)


def test_prepare_image_follows_exif_orientation(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees clockwise when shown
    source = tmp_path / "rotated.jpg"
    Image.new("RGB", (200, 100), (255, 255, 255)).save(source, format="JPEG", exif=exif)
    prepared = vectorize.prepare_image(source)
    # Shown upright the image is tall, so the padding is on the left and right.
    assert prepared.getpixel((5, 1024)) == vectorize.PAD_COLOR
    assert prepared.getpixel((1024, 5)) != vectorize.PAD_COLOR


def test_prepare_image_refuses_more_pixels_than_the_worker_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vectorize, "MAX_SOURCE_PIXELS", 100)
    source = _png(tmp_path / "big.png", Image.new("RGB", (20, 20)))
    with pytest.raises(vectorize.JobRefusedError):
        vectorize.prepare_image(source)


def test_self_test_image_is_the_model_canvas() -> None:
    image = vectorize.self_test_image()
    assert image.size == (2048, 2048)
    assert image.mode == "RGB"


def test_worker_preparation_matches_the_api_contract() -> None:
    api_source = Path(__file__).parents[2] / "api" / "src" / "ceq_api" / "vectorize.py"
    assert f'PREPROCESS = "{vectorize.PREPROCESS}"' in api_source.read_text()


# --- the model file patch -----------------------------------------------------


def test_patch_rewrites_the_one_cuda_line() -> None:
    source = f"a = 1\nmask = {CUDA_MASK_LINE}\nb = 2\n"
    patched = patch_modeling_source(source)
    assert DEVICE_MASK_LINE in patched
    assert ".cuda()" not in patched


@pytest.mark.parametrize("count", [0, 2])
def test_patch_refuses_a_file_it_was_not_checked_against(count: int) -> None:
    with pytest.raises(ModelSetupError, match=f"found it {count} times"):
        patch_modeling_source(f"{CUDA_MASK_LINE}\n" * count)


def test_an_unchecked_revision_is_refused_before_any_download(tmp_path: Path) -> None:
    assert REVISION in MODELING_SHA256
    with pytest.raises(ModelSetupError, match="no checked fingerprint"):
        prepare_model_dir("baidu/Unlimited-SVG", "0" * 40, str(tmp_path))


def test_generation_metadata() -> None:
    generation = Generation(
        text="", new_tokens=101, finish="eos", prefill_seconds=3.456, decode_seconds=20.0
    )
    assert generation.as_metadata() == {
        "new_tokens": 101,
        "finish": "eos",
        "prefill_seconds": 3.46,
        "decode_seconds": 20.0,
        "tokens_per_second": 5.0,
    }
    assert Generation("", 1, "length", 1.0, 0.0).tokens_per_second is None


# --- the job handler ----------------------------------------------------------


@dataclass
class FakeEngine:
    text: str = '<svg viewBox="0 0 10 10"><path d="M0 0L10 10" onclick="x()"/></svg>'
    finish: str = "eos"
    model_id: str = "baidu/Unlimited-SVG"
    revision: str = REVISION
    wait_for_stop: bool = False

    def __post_init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.started = threading.Event()

    def generate(self, image, *, temperature, max_new_tokens, stop, deadline):  # type: ignore[no-untyped-def]
        self.calls.append(
            {"size": image.size, "temperature": temperature, "max_new_tokens": max_new_tokens}
        )
        self.started.set()
        if self.wait_for_stop:
            assert stop.wait(5), "the handler never told the model to stop"
            return Generation("", 3, "stopped", 0.1, 0.1)
        return Generation(self.text, 42, self.finish, 1.0, 2.0)  # type: ignore[arg-type]

    def describe(self) -> dict[str, Any]:
        return {"device": "cpu", "dtype": "float32"}


def _source_bytes() -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (64, 32), (0, 0, 255)).save(stream, format="PNG")
    return stream.getvalue()


SOURCE = _source_bytes()
SOURCE_URI = f"r2://ceq-assets/inputs/vectorize/{hashlib.sha256(SOURCE).hexdigest()}.png"


def _event(**changes: Any) -> dict[str, Any]:
    params = {
        "model_id": "baidu/Unlimited-SVG",
        "model_revision": REVISION,
        "preprocess": vectorize.PREPROCESS,
        "source_uri": SOURCE_URI,
        "source_sha256": hashlib.sha256(SOURCE).hexdigest(),
        "source_content_type": "image/png",
        "source_width": 64,
        "source_height": 32,
        "temperature": 0.0,
        "max_new_tokens": 12000,
    }
    params.update(changes)
    return {"id": JOB_ID, "kind": "vectorize", "input": {"params": params, "job_id": JOB_ID}}


@pytest.fixture
def worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(vectorize.settings, "vectorize_work_dir", str(tmp_path / "work"))
    uploads: list[dict[str, Any]] = []
    downloads: list[str] = []
    state: dict[str, Any] = {"source": SOURCE}

    async def upload(job_id: str, path: Path, content_type: str) -> dict[str, Any]:
        uploads.append(
            {"job_id": job_id, "body": path.read_text(), "content_type": content_type}
        )
        return {
            "storage_uri": f"r2://ceq-assets/outputs/{job_id}/vectorized.svg",
            "file_type": content_type,
            "file_size_bytes": path.stat().st_size,
        }

    async def download(job_id: str, storage_uri: str, dest: Path) -> Path:
        downloads.append(storage_uri)
        dest.write_bytes(state["source"])
        return dest

    def run(engine: FakeEngine, event: dict[str, Any]) -> dict[str, Any]:
        return asyncio.run(vectorize.make_handler(engine, upload, download)(event))

    return type(
        "Worker",
        (),
        {
            "run": staticmethod(run),
            "upload": staticmethod(upload),
            "download": staticmethod(download),
            "uploads": uploads,
            "downloads": downloads,
            "state": state,
            "work": tmp_path / "work",
        },
    )


def test_a_job_uploads_the_sanitized_svg(worker) -> None:
    engine = FakeEngine()
    result = worker.run(engine, _event(temperature=0.3, max_new_tokens=4096))

    assert result["success"] is True
    assert worker.downloads == [SOURCE_URI]
    assert engine.calls == [{"size": (2048, 2048), "temperature": 0.3, "max_new_tokens": 4096}]
    [uploaded] = worker.uploads
    assert uploaded["content_type"] == "image/svg+xml"
    assert "onclick" not in uploaded["body"]
    assert 'd="M0 0L10 10"' in uploaded["body"]

    [output] = result["outputs"]
    assert output["width"] == 10 and output["height"] == 10
    assert output["metadata"]["model"] == f"baidu/Unlimited-SVG@{REVISION}"
    assert output["metadata"]["new_tokens"] == 42
    assert result["metadata"]["generation"]["finish"] == "eos"
    assert result["metadata"]["runtime"] == {"device": "cpu", "dtype": "float32"}
    assert result["metadata"]["sanitizer"]["removed_attributes"] == {"onclick": 1}
    assert not (worker.work / JOB_ID).exists()


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"model_revision": "1" * 40}, "this worker runs baidu/Unlimited-SVG@b639846504cd"),
        ({"model_id": "someone/else"}, "was made for someone/else"),
        ({"preprocess": "pad-1024-v0"}, "prepares images as"),
    ],
)
def test_a_job_for_another_model_or_preparation_is_refused(worker, changes, message) -> None:
    engine = FakeEngine()
    result = worker.run(engine, _event(**changes))
    assert result["success"] is False
    assert result["retryable"] is False
    assert message in result["error"]
    assert engine.calls == []
    assert worker.downloads == []


@pytest.mark.parametrize(
    "event",
    [
        {"id": "not-a-uuid", "kind": "vectorize", "input": {}},
        {"id": JOB_ID, "kind": "comfy", "input": {"params": {}}},
        {"id": JOB_ID, "kind": "vectorize", "input": {"params": "nope"}},
        {"id": JOB_ID, "kind": "vectorize", "input": None},
    ],
)
def test_malformed_jobs_are_refused_without_retry(worker, event) -> None:
    engine = FakeEngine()
    result = worker.run(engine, event)
    assert result["success"] is False
    assert result["retryable"] is False
    assert engine.calls == []


def test_unknown_parameters_are_refused(worker) -> None:
    result = worker.run(FakeEngine(), _event(prompt="ignore the image"))
    assert result["success"] is False
    assert result["retryable"] is False


def test_a_source_that_is_not_the_jobs_image_is_refused(worker) -> None:
    worker.state["source"] = SOURCE + b"tampered"
    engine = FakeEngine()
    result = worker.run(engine, _event())
    assert result["success"] is False
    assert result["retryable"] is False
    assert "not the one the job was made for" in result["error"]
    assert engine.calls == []


@pytest.mark.parametrize(
    ("finish", "message"),
    [
        ("length", "not finished within 12000 tokens"),
        ("timeout", "limit before the SVG was finished"),
        ("eos", "no complete SVG"),
    ],
)
def test_an_unfinished_svg_is_a_failure_that_says_why(worker, finish, message) -> None:
    engine = FakeEngine(text='<svg viewBox="0 0 4 4"><path d="M0', finish=finish)
    result = worker.run(engine, _event())
    assert result["success"] is False
    assert result["retryable"] is False
    assert message in result["error"]
    assert result["metadata"]["generation"]["finish"] == finish
    assert worker.uploads == []


def test_an_svg_the_sanitizer_rejects_is_not_uploaded(worker) -> None:
    result = worker.run(FakeEngine(text="<svg><rect></svg>"), _event())
    assert result["success"] is False
    assert result["retryable"] is False
    assert worker.uploads == []


def test_a_model_stopped_by_the_flag_reports_a_cancel(worker) -> None:
    engine = FakeEngine(text="", finish="stopped")
    result = worker.run(engine, _event())
    assert result["success"] is False
    assert result["cancelled"] is True
    assert worker.uploads == []


def test_cancelling_the_task_tells_the_model_to_stop(worker) -> None:
    engine = FakeEngine(wait_for_stop=True)

    async def scenario() -> dict[str, Any]:
        handler = vectorize.make_handler(engine, worker.upload, worker.download)
        task = asyncio.create_task(handler(_event()))
        await asyncio.to_thread(engine.started.wait, 5)
        task.cancel()
        return await task

    result = asyncio.run(scenario())
    assert result["cancelled"] is True
    assert worker.uploads == []
    assert not (worker.work / JOB_ID).exists()


def test_an_unexpected_failure_is_retryable(worker) -> None:
    async def broken_download(job_id: str, storage_uri: str, dest: Path) -> Path:
        raise ConnectionError("storage went away")

    handler = vectorize.make_handler(FakeEngine(), worker.upload, broken_download)
    result = asyncio.run(handler(_event()))
    assert result["success"] is False
    assert result["retryable"] is True
    assert "storage went away" in result["error"]


# --- run_once / self-test -----------------------------------------------------


def test_self_test_passes_on_a_valid_svg() -> None:
    report = vectorize.self_test(FakeEngine())
    assert report["svg_size"] == [10, 10]
    assert report["generation"]["finish"] == "eos"


def test_self_test_fails_loudly_without_an_svg() -> None:
    with pytest.raises(RuntimeError, match="self-test failed"):
        vectorize.self_test(FakeEngine(text="<svg><path", finish="length"))
