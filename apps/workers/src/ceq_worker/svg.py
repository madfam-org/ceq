"""SVG written by a model: find it, then keep only what draws.

The vectorize model writes SVG source as text. That text is untrusted: SVG can
carry scripts, event handlers, links, embedded HTML and references to other
hosts, and an SVG opened directly in a browser runs them. Every SVG CEQ stores
goes through ``sanitize_svg`` first:

- It is parsed with ``defusedxml``: no DTD, no entities, no external
  references, so a document cannot expand or read files while being parsed.
- Elements are an allow-list of static drawing elements. ``script``,
  ``foreignObject``, ``a``, ``image``, ``feImage``, ``iframe`` and every
  animation element (``set`` and ``animate`` can rewrite an ``href``) are
  removed with their content.
- Attributes are an allow-list too. Event handlers (``on*``) are never on it.
  ``href`` and ``xlink:href`` may only point inside the document (``#id``).
  A value that names ``javascript:`` or a ``url(...)`` that is not ``#id``
  is removed.
- ``<style>`` survives only when it imports nothing and every ``url(...)`` in
  it is ``#id``.

What was removed is counted and returned, so a job's metadata says how much
the sanitizer had to cut.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from xml.etree import ElementTree

from defusedxml import ElementTree as SafeElementTree
from defusedxml.common import DefusedXmlException

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XML_NS = "http://www.w3.org/XML/1998/namespace"

_SVG_BLOCK = re.compile(r"<svg\b.*?</svg>", re.DOTALL | re.IGNORECASE)

ALLOWED_ELEMENTS = frozenset(
    {
        "svg", "g", "defs", "symbol", "use", "title", "desc", "style",
        "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
        "text", "tspan", "textPath",
        "linearGradient", "radialGradient", "stop", "pattern",
        "clipPath", "mask", "marker",
        "filter", "feBlend", "feColorMatrix", "feComponentTransfer", "feComposite",
        "feConvolveMatrix", "feDiffuseLighting", "feDisplacementMap", "feDistantLight",
        "feDropShadow", "feFlood", "feFuncA", "feFuncB", "feFuncG", "feFuncR",
        "feGaussianBlur", "feMerge", "feMergeNode", "feMorphology", "feOffset",
        "fePointLight", "feSpecularLighting", "feSpotLight", "feTile", "feTurbulence",
    }
)

ALLOWED_ATTRIBUTES = frozenset(
    {
        # structure and geometry
        "id", "class", "style", "transform", "viewBox", "preserveAspectRatio",
        "version", "width", "height", "x", "y", "x1", "y1", "x2", "y2",
        "cx", "cy", "r", "rx", "ry", "fx", "fy", "fr", "d", "points", "pathLength",
        "href",
        # paint
        "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width",
        "stroke-linecap", "stroke-linejoin", "stroke-miterlimit", "stroke-dasharray",
        "stroke-dashoffset", "stroke-opacity", "opacity", "color", "display",
        "visibility", "overflow", "paint-order", "vector-effect", "mix-blend-mode",
        "isolation", "shape-rendering", "text-rendering", "image-rendering",
        "color-interpolation", "color-interpolation-filters",
        # references inside the document
        "clip-path", "clip-rule", "mask", "filter", "marker-start", "marker-mid",
        "marker-end",
        # gradients, patterns, clips, masks, markers
        "gradientUnits", "gradientTransform", "spreadMethod", "offset",
        "stop-color", "stop-opacity", "patternUnits", "patternContentUnits",
        "patternTransform", "clipPathUnits", "maskUnits", "maskContentUnits",
        "markerWidth", "markerHeight", "markerUnits", "refX", "refY", "orient",
        # filter primitives
        "filterUnits", "primitiveUnits", "in", "in2", "result", "stdDeviation",
        "dx", "dy", "mode", "type", "values", "operator", "k1", "k2", "k3", "k4",
        "flood-color", "flood-opacity", "radius", "baseFrequency", "numOctaves",
        "seed", "stitchTiles", "scale", "xChannelSelector", "yChannelSelector",
        "tableValues", "slope", "intercept", "amplitude", "exponent", "order",
        "kernelMatrix", "divisor", "bias", "targetX", "targetY", "edgeMode",
        "preserveAlpha", "surfaceScale", "diffuseConstant", "specularConstant",
        "specularExponent", "kernelUnitLength", "azimuth", "elevation", "z",
        "pointsAtX", "pointsAtY", "pointsAtZ", "limitingConeAngle", "lighting-color",
        # text
        "font-family", "font-size", "font-weight", "font-style", "font-variant",
        "font-stretch", "text-anchor", "dominant-baseline", "alignment-baseline",
        "baseline-shift", "letter-spacing", "word-spacing", "text-decoration",
        "writing-mode", "textLength", "lengthAdjust", "startOffset", "rotate",
        "space",
    }
)

_URL = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE | re.DOTALL)
# A CSS escape (a backslash) could spell any of these; nothing that draws needs one.
_FORBIDDEN_VALUE = re.compile(
    r"javascript\s*:|vbscript\s*:|\bdata\s*:|expression\s*\(|@import|\\", re.IGNORECASE
)
_LENGTH = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*(px)?\s*$")


class SvgRejectedError(ValueError):
    """The text is not an SVG this worker will store."""


@dataclass
class SanitizeReport:
    removed_elements: Counter[str] = field(default_factory=Counter)
    removed_attributes: Counter[str] = field(default_factory=Counter)
    removed_styles: int = 0

    def as_metadata(self) -> dict[str, object]:
        return {
            "removed_elements": dict(self.removed_elements),
            "removed_attributes": dict(self.removed_attributes),
            "removed_styles": self.removed_styles,
        }


def extract_svg(text: str) -> str | None:
    """The first complete ``<svg>...</svg>`` block in model output, if any.

    The same rule the upstream examples use. A run cut off by its token limit
    has no closing tag and yields None.
    """
    match = _SVG_BLOCK.search(text or "")
    return match.group() if match else None


def _local(name: str) -> tuple[str | None, str]:
    """Split ``{namespace}local`` into its parts."""
    if name.startswith("{"):
        namespace, _, local = name[1:].partition("}")
        return namespace, local
    return None, name


def _safe_reference_value(value: str) -> bool:
    """A value may use ``url(#id)`` and nothing that loads or runs anything."""
    if _FORBIDDEN_VALUE.search(value):
        return False
    return all(target.strip().startswith("#") for _, target in _URL.findall(value))


def _clean(element: ElementTree.Element, report: SanitizeReport) -> None:
    for child in list(element):
        if not isinstance(child.tag, str):
            # A comment or processing instruction: drawn by nothing.
            element.remove(child)
            continue
        namespace, local = _local(child.tag)
        if namespace not in (None, SVG_NS) or local not in ALLOWED_ELEMENTS:
            report.removed_elements[local] += 1
            element.remove(child)
            continue
        if local == "style" and not _safe_reference_value(child.text or ""):
            report.removed_styles += 1
            element.remove(child)
            continue
        _clean_attributes(child, report)
        _clean(child, report)


def _clean_attributes(element: ElementTree.Element, report: SanitizeReport) -> None:
    for name in list(element.attrib):
        namespace, local = _local(name)
        value = element.attrib[name]
        keep = (
            namespace in (None, XLINK_NS, XML_NS)
            and local in ALLOWED_ATTRIBUTES
            and (namespace != XML_NS or local == "space")
            and (namespace != XLINK_NS or local == "href")
        )
        if keep and local == "href":
            keep = value.strip().startswith("#")
        elif keep:
            keep = _safe_reference_value(value)
        if not keep:
            report.removed_attributes[local] += 1
            del element.attrib[name]


def _dimension(value: str | None) -> float | None:
    match = _LENGTH.match(value or "")
    return float(match.group(1)) if match else None


def svg_size(root: ElementTree.Element) -> tuple[int | None, int | None]:
    """Width and height the document declares, from viewBox or width/height."""
    view_box = (root.get("viewBox") or "").replace(",", " ").split()
    if len(view_box) == 4:
        try:
            width, height = float(view_box[2]), float(view_box[3])
            if width > 0 and height > 0:
                return round(width), round(height)
        except ValueError:
            pass
    width, height = _dimension(root.get("width")), _dimension(root.get("height"))
    return (round(width) if width else None, round(height) if height else None)


def sanitize_svg(svg_text: str, *, max_bytes: int) -> tuple[str, SanitizeReport, tuple[int | None, int | None]]:
    """Return a sanitized SVG document, what was removed, and its declared size.

    Raises ``SvgRejectedError`` when the text does not parse, is not an
    ``<svg>`` root, or is still over ``max_bytes`` once cleaned.
    """
    try:
        root = SafeElementTree.fromstring(
            svg_text, forbid_dtd=True, forbid_entities=True, forbid_external=True
        )
    except (ElementTree.ParseError, DefusedXmlException, ValueError) as exc:
        raise SvgRejectedError(f"the model's SVG does not parse: {exc}") from None

    namespace, local = _local(root.tag)
    if local != "svg" or namespace not in (None, SVG_NS):
        raise SvgRejectedError("the document's root is not <svg>")

    report = SanitizeReport()
    _clean_attributes(root, report)
    _clean(root, report)

    if namespace is None:
        # Without the namespace a browser does not draw it as SVG. Rename every
        # tag into it so the output is one consistent document.
        for element in root.iter():
            if isinstance(element.tag, str) and not element.tag.startswith("{"):
                element.tag = f"{{{SVG_NS}}}{element.tag}"

    ElementTree.register_namespace("", SVG_NS)
    ElementTree.register_namespace("xlink", XLINK_NS)
    cleaned = ElementTree.tostring(root, encoding="unicode")
    if len(cleaned.encode("utf-8")) > max_bytes:
        raise SvgRejectedError(f"the SVG is over {max_bytes} bytes")
    return cleaned, report, svg_size(root)
