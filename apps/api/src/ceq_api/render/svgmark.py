"""A brand mark given as SVG: checked, then written into a larger drawing.

A mark arrives as a string in a render request. Before it is drawn it must be what it says it is: a self-contained
SVG drawing. :func:`parse` refuses anything else: a file that is not XML, a root that is not ``<svg>``, an element
outside the drawing set below, a reference to anything outside the file (an address, an embedded picture, a
script), an entity declaration.

:func:`embed` then writes the mark as a nested ``<svg>`` at a place and a size. Its ids are prefixed so two marks in
one drawing cannot collide. A ``<text>`` element is replaced by the outline of its letters in a bundled typeface
(:mod:`ceq_api.render.typeset`): a mark that carries live text looks different on every machine, and a render here
must not depend on the machine's fonts.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET  # noqa: S405 - entity declarations are refused before parsing
from collections.abc import Iterator

from ceq_api.render import typeset

SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
MAX_BYTES = 262_144

#: The drawing elements a mark may hold. No picture, script, link, foreign content, animation or style sheet.
ELEMENTS = frozenset(
    {
        "svg",
        "g",
        "defs",
        "title",
        "desc",
        "path",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "linearGradient",
        "radialGradient",
        "stop",
        "clipPath",
        "mask",
        "text",
    }
)
#: Root attributes that place or describe the file; the place is set by :func:`embed`.
_ROOT_DROPPED = frozenset(
    {"x", "y", "width", "height", "viewBox", "preserveAspectRatio", "version", "role", "id"}
)
_PROLOG = re.compile(r"^\s*(?:<\?xml[^>]*\?>\s*)?(?:<!DOCTYPE\s+svg\b[^>\[]*>\s*)?", re.IGNORECASE)
_URL = re.compile(r"url\(\s*(['\"]?)\s*([^)'\"]*)\s*\1\s*\)")
_LENGTH = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(px)?\s*$")
_PERCENT = re.compile(r"^\s*(-?\d+(?:\.\d+)?)%\s*$")
_WEIGHTS = {"normal": 400, "bold": 700}


class MarkError(ValueError):
    """A mark that is not a self-contained SVG drawing."""


def _local(name: str) -> tuple[str, str]:
    """A qualified name as (namespace, local name)."""
    if name.startswith("{"):
        namespace, _, local = name[1:].partition("}")
        return namespace, local
    return "", name


def _walk(element: ET.Element) -> Iterator[ET.Element]:
    yield element
    for child in element:
        yield from _walk(child)


def parse(mark: str) -> ET.Element:
    """The mark's root element, or :class:`MarkError` saying why it is not a self-contained SVG drawing."""
    if not isinstance(mark, str) or not mark.strip():
        raise MarkError("the mark is not SVG: it is empty")
    if len(mark.encode("utf-8")) > MAX_BYTES:
        raise MarkError(f"the mark is larger than {MAX_BYTES} bytes")
    if "<!ENTITY" in mark.upper():
        raise MarkError("the mark is not a self-contained SVG: it declares an entity")
    body = _PROLOG.sub("", mark, count=1)
    if "<!DOCTYPE" in body.upper():
        raise MarkError("the mark is not SVG: its document type is not SVG's")
    try:
        root = ET.fromstring(body)  # noqa: S314 - no entity declaration reaches this line
    except ET.ParseError as exc:
        raise MarkError(f"the mark is not SVG: it does not parse as XML ({exc})") from None
    if _local(root.tag) != (SVG, "svg"):
        raise MarkError(f"the mark is not SVG: its root element is <{_local(root.tag)[1]}>")
    for element in _walk(root):
        namespace, tag = _local(element.tag)
        if namespace != SVG or tag not in ELEMENTS:
            raise MarkError(
                f"the mark holds <{tag}>, which is not a drawing element a mark may hold"
            )
        if tag == "text" and len(element):
            raise MarkError(
                "the mark holds a <text> with elements inside it; write it as one run of letters"
            )
        for name, value in element.attrib.items():
            attribute_namespace, attribute = _local(name)
            if attribute.lower().startswith("on"):
                raise MarkError(f"the mark carries a script: the attribute {attribute!r}")
            if attribute == "href" and not value.startswith("#"):
                raise MarkError(
                    "the mark points outside itself: an href that is not one of its own ids"
                )
            if attribute_namespace not in ("", XLINK, "http://www.w3.org/XML/1998/namespace"):
                continue
            for _, target in _URL.findall(value):
                if not target.startswith("#"):
                    raise MarkError(
                        "the mark points outside itself: a url() that is not one of its own ids"
                    )
            if "javascript:" in value.lower() or "@import" in value.lower():
                raise MarkError("the mark carries a script or an import")
    return root


def _number(value: str | None, whole: float | None = None) -> float | None:
    """A length of the mark as a number: plain or in px, or a percentage of `whole`."""
    if value is None:
        return None
    match = _LENGTH.match(value)
    if match:
        return float(match.group(1))
    percent = _PERCENT.match(value)
    if percent and whole is not None:
        return float(percent.group(1)) * whole / 100
    raise MarkError(f"the mark has a length this template cannot read: {value!r}")


def _box(root: ET.Element) -> tuple[tuple[float, float, float, float], str]:
    """The mark's own box and how it is fitted: its viewBox, or its width and height stretched as a browser does."""
    view = root.get("viewBox")
    if view:
        parts = re.split(r"[\s,]+", view.strip())
        if len(parts) != 4:
            raise MarkError(f"the mark's viewBox is not four numbers: {view!r}")
        try:
            x, y, w, h = (float(part) for part in parts)
        except ValueError:
            raise MarkError(f"the mark's viewBox is not four numbers: {view!r}") from None
        if w <= 0 or h <= 0:
            raise MarkError("the mark's viewBox has no area")
        return (x, y, w, h), root.get("preserveAspectRatio") or "xMidYMid meet"
    width, height = _number(root.get("width")), _number(root.get("height"))
    if not width or not height or width <= 0 or height <= 0:
        raise MarkError("the mark has neither a viewBox nor a width and a height")
    return (0.0, 0.0, width, height), "none"


def size(mark: str) -> tuple[float, float]:
    """The mark's own width and height."""
    (_, _, width, height), _ = _box(parse(mark))
    return width, height


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


def _outlined(element: ET.Element, box: tuple[float, float, float, float], language: str) -> str:
    """A ``<text>`` element as a ``<path>``: its letters' outlines in a bundled typeface."""
    text = " ".join((element.text or "").split())
    if not text:
        return ""
    family, font_size = element.get("font-family"), _number(element.get("font-size"))
    if not family or not font_size:
        raise MarkError("a <text> in the mark must carry its own font-family and font-size")
    weight_text = (element.get("font-weight") or "400").strip().lower()
    try:
        weight = _WEIGHTS.get(weight_text) or int(weight_text)
    except ValueError:
        raise MarkError(
            f"a <text> in the mark has a font-weight this template cannot read: {weight_text!r}"
        ) from None
    try:
        setter = typeset.Setter(typeset.resolve(family, weight, font_size), font_size, language)
        width = setter.width(text)
        x = _number(element.get("x"), box[2]) or 0.0
        y = _number(element.get("y"), box[3]) or 0.0
        anchor = (element.get("text-anchor") or "start").strip()
        if anchor not in ("start", "middle", "end"):
            raise MarkError(
                f"a <text> in the mark has a text-anchor this template cannot read: {anchor!r}"
            )
        x -= {"start": 0.0, "middle": width / 2, "end": width}[anchor]
        baseline = (element.get("dominant-baseline") or "auto").strip()
        metrics = setter.metrics
        if baseline == "middle":
            y += metrics.x_height / 2
        elif baseline == "central":
            y += (metrics.ascent - metrics.descent) / 2
        elif baseline not in ("auto", "alphabetic"):
            raise MarkError(
                f"a <text> in the mark has a dominant-baseline this template cannot read: {baseline!r}"
            )
        outline = setter.outline(text, x, y)
    except typeset.TypefaceError as exc:
        raise MarkError(f"a <text> in the mark cannot be set: {exc}") from None
    kept = "".join(
        f' {name}="{_escape(element.get(name, ""))}"'
        for name in ("fill", "opacity", "transform")
        if element.get(name)
    )
    return f'<path d="{outline}"{kept}/>'


def _write(
    element: ET.Element, prefix: str, box: tuple[float, float, float, float], language: str
) -> str:
    _, tag = _local(element.tag)
    if tag == "text":
        return _outlined(element, box, language)
    if tag in ("title", "desc"):
        return ""
    attributes = ""
    for name, value in element.attrib.items():
        namespace, attribute = _local(name)
        if namespace not in ("", XLINK):
            # An attribute of another vocabulary (an editor's own) is not part of the drawing, and written without
            # its namespace it would become one.
            continue
        if attribute == "id":
            value = prefix + value
        elif attribute == "href":
            value = "#" + prefix + value[1:]
        else:
            value = _URL.sub(lambda match: f"url(#{prefix}{match.group(2)[1:]})", value)
        attributes += f' {attribute}="{_escape(value)}"'
    inner = "".join(_write(child, prefix, box, language) for child in element)
    return f"<{tag}{attributes}>{inner}</{tag}>" if inner else f"<{tag}{attributes}/>"


def embed(
    mark: str, x: float, y: float, width: float, height: float, prefix: str, language: str = "en"
) -> str:
    """The mark as a nested ``<svg>`` at (x, y), `width` by `height`, its ids prefixed with `prefix`."""
    root = parse(mark)
    box, fit = _box(root)
    n = typeset.number
    attributes = (
        f'x="{n(x)}" y="{n(y)}" width="{n(width)}" height="{n(height)}" '
        f'viewBox="{n(box[0])} {n(box[1])} {n(box[2])} {n(box[3])}" preserveAspectRatio="{_escape(fit)}"'
    )
    for name, value in root.attrib.items():
        namespace, attribute = _local(name)
        if namespace or attribute in _ROOT_DROPPED or attribute.startswith("aria-"):
            continue
        attributes += f' {attribute}="{_escape(_URL.sub(lambda m: f"url(#{prefix}{m.group(2)[1:]})", value))}"'
    inner = "".join(_write(child, prefix, box, language) for child in root)
    return f"<svg {attributes}>{inner}</svg>"
