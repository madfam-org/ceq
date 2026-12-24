"""Set type without a browser: bundled typefaces, HarfBuzz shaping, glyph outlines as SVG path data.

A browser fetches a typeface when it draws. A renderer here must not: the same input has to give the same bytes on
every machine, with no network. So every typeface is a file in ``assets/fonts/`` (made and recorded by
``scripts/vendor-link-preview-fonts.py``, licence read first), text is shaped by HarfBuzz as a browser shapes it,
and each glyph is written out as its outline. The rasteriser then only fills paths.

Every bundled font is STATIC (one weight, one width, one optical size), so its outlines and advances are whole
numbers and nothing here depends on how a library rounds an interpolation.

Which file a CSS ``font-family`` list resolves to is :func:`resolve`: the first name of the list that is bundled,
then CSS's own rule for the nearest weight. The three generic names stand in for system typefaces that cannot be
bundled; the table says for which.
"""

from __future__ import annotations

import functools
import math
import re
import struct
from dataclasses import dataclass
from pathlib import Path

import uharfbuzz as hb

FONT_DIR = Path(__file__).parent / "assets" / "fonts"

#: family name as CSS writes it, lowercased -> the weights bundled and their files.
#: ``{size}`` in a file name is the optical size; :data:`OPTICAL` lists the sizes bundled.
FAMILIES: dict[str, dict[int, str]] = {
    "figtree": {500: "Figtree-500.ttf", 600: "Figtree-600.ttf"},
    "amarante": {400: "Amarante-Regular.ttf"},
    "archivo": {800: "Archivo-800.ttf"},
    "inter": {700: "Inter-700.ttf"},
    "source serif 4": {600: "SourceSerif4-600-opsz60.ttf"},
    "fraunces": {600: "Fraunces-600-opsz{size}.ttf"},
    "sora": {700: "Sora-700.ttf"},
    "cardo": {700: "Cardo-Bold.ttf"},
    "inter tight": {700: "InterTight-700.ttf"},
    "jetbrains mono": {700: "JetBrainsMono-700.ttf"},
    "roboto": {300: "Roboto-300.ttf"},
    # The generic names. Each stands in for system typefaces whose licence does not let them be bundled:
    #   serif       Georgia, Iowan Old Style, Cambria. Gelasio is drawn to Georgia's metrics, and is bundled at the
    #               two weights Georgia has, so a weight between them resolves as it does with Georgia.
    #   monospace   SF Mono, Menlo. DejaVu Sans Mono is the design Menlo was made from.
    #   sans-serif  the system's interface face (San Francisco, Segoe UI, Arial). Inter is the nearest bundled.
    "serif": {400: "Gelasio-400.ttf", 700: "Gelasio-700.ttf"},
    "monospace": {700: "DejaVuSansMono-Bold.ttf"},
    "sans-serif": {700: "Inter-700.ttf"},
}
#: Optical sizes bundled for a family whose file name carries ``{size}``. A browser follows the font size through
#: the axis; the nearest bundled size is used.
OPTICAL: dict[str, tuple[int, ...]] = {"fraunces": (60, 72, 84)}
GENERIC = frozenset({"serif", "sans-serif", "monospace"})
#: Where a stand-in is placed by the metrics of the face it stands in for: (ascent, descent, units per em).
#: Gelasio has Georgia's widths, x-height and capital height, but a deeper descent, which would lift it in its box
#: by four pixels at the sizes a card uses. Georgia's two numbers (its `hhea` table) put it where Georgia sat.
STAND_IN_METRICS: dict[str, tuple[int, int, int]] = {"serif": (1878, 449, 2048)}

_FAMILY_NAME = re.compile(r"""\s*(?:'([^']*)'|"([^"]*)"|([^,'"]+?))\s*(?:,|$)""")


class TypefaceError(ValueError):
    """A typeface that cannot be set: not bundled, or without a glyph the text needs."""


@dataclass(frozen=True)
class Typeface:
    """What a ``font-family`` list resolved to."""

    asked: str  # the list as written
    weight_asked: int
    family: str  # the name of the list that is bundled
    weight: int  # the bundled weight used
    file: str

    @property
    def substituted(self) -> bool:
        """Whether the first name of the list is not the one drawn, or the weight asked is not the one used."""
        names = family_names(self.asked)
        return not names or names[0] != self.family or self.weight != self.weight_asked


def family_names(stack: str) -> list[str]:
    """The names of a CSS ``font-family`` list, in order, lowercased, quotes removed."""
    names, position = [], 0
    while position < len(stack):
        match = _FAMILY_NAME.match(stack, position)
        if not match or match.end() == position:
            break
        name = next(group for group in match.groups() if group is not None)
        names.append(" ".join(name.split()).lower())
        position = match.end()
    return names


def nearest_weight(asked: int, bundled: list[int]) -> int:
    """CSS Fonts 4, §5.2: the bundled weight a browser would take for `asked`."""
    if asked in bundled:
        return asked
    below = sorted((w for w in bundled if w < asked), reverse=True)
    above = sorted(w for w in bundled if w > asked)
    if 400 <= asked <= 500:
        order = [w for w in above if w <= 500] + below + [w for w in above if w > 500]
    elif asked < 400:
        order = below + above
    else:
        order = above + below
    return order[0]


def resolve(stack: str, weight: int, size: float) -> Typeface:
    """The bundled file a ``font-family`` list resolves to at `weight` and `size`."""
    for name in family_names(stack):
        weights = FAMILIES.get(name)
        if not weights:
            continue
        used = nearest_weight(weight, sorted(weights))
        file = weights[used]
        if "{size}" in file:
            optical = min(OPTICAL[name], key=lambda bundled: (abs(bundled - size), bundled))
            file = file.format(size=optical)
        return Typeface(asked=stack, weight_asked=weight, family=name, weight=used, file=file)
    named = sorted(name for name in FAMILIES if name not in GENERIC)
    raise TypefaceError(
        f"no typeface of {stack!r} is bundled, and the list ends in no generic name; "
        f"bundled: {', '.join(named)}; generic: {', '.join(sorted(GENERIC))}"
    )


@functools.lru_cache(maxsize=64)
def _font(file: str) -> hb.Font:
    path = FONT_DIR / file
    if not path.is_file():
        raise TypefaceError(f"bundled typeface file is missing: {file}")
    return hb.Font(hb.Face(hb.Blob.from_file_path(str(path))))


def number(value: float) -> str:
    """A coordinate as the SVG writes it: two decimals, no trailing zeros, never «-0»."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


class _Outline:
    """Collects one glyph's outline, placed and scaled, as SVG path data."""

    def __init__(self, x: float, y: float, scale: float) -> None:
        self._x, self._y, self._scale = x, y, scale
        self.parts: list[str] = []

    def _at(self, point: tuple[float, float]) -> str:
        return (
            f"{number(self._x + point[0] * self._scale)} {number(self._y - point[1] * self._scale)}"
        )

    def moveTo(self, point: tuple[float, float]) -> None:  # noqa: N802 - the pen protocol's names
        self.parts.append(f"M{self._at(point)}")

    def lineTo(self, point: tuple[float, float]) -> None:  # noqa: N802
        self.parts.append(f"L{self._at(point)}")

    def qCurveTo(self, control: tuple[float, float], point: tuple[float, float]) -> None:  # noqa: N802
        self.parts.append(f"Q{self._at(control)} {self._at(point)}")

    def curveTo(  # noqa: N802
        self, first: tuple[float, float], second: tuple[float, float], point: tuple[float, float]
    ) -> None:
        self.parts.append(f"C{self._at(first)} {self._at(second)} {self._at(point)}")

    def closePath(self) -> None:  # noqa: N802
        self.parts.append("Z")

    def endPath(self) -> None:  # noqa: N802
        pass


@dataclass(frozen=True)
class Metrics:
    """A typeface's vertical metrics at a size, in pixels, as the font's `hhea` table gives them."""

    ascent: float
    descent: float
    line_gap: float
    x_height: float
    cap_height: float


class Setter:
    """One typeface at one size: measures a string, and writes it as outlines."""

    def __init__(
        self, face: Typeface, size: float, language: str = "en", letter_spacing: float = 0.0
    ) -> None:
        self.face = face
        self.size = size
        self.language = language
        self.letter_spacing = letter_spacing
        self._hb = _font(face.file)
        self._scale = size / self._hb.face.upem

    @property
    def metrics(self) -> Metrics:
        tag = hb.OTMetricsTag
        position = self._hb.get_metric_position_with_fallback
        return Metrics(
            ascent=position(tag.HORIZONTAL_ASCENDER) * self._scale,
            descent=-position(tag.HORIZONTAL_DESCENDER) * self._scale,
            line_gap=position(tag.HORIZONTAL_LINE_GAP) * self._scale,
            x_height=position(tag.X_HEIGHT) * self._scale,
            cap_height=position(tag.CAP_HEIGHT) * self._scale,
        )

    @property
    def rounded(self) -> tuple[int, int]:
        """The ascent and the descent in whole pixels, as Chrome rounds them for layout.

        Chrome holds a font's metrics as single-precision ratios of its em, so a metric that falls exactly on half
        a pixel (Figtree's ascent of 0.95 em at 50 px) rounds the way the single-precision value falls, not the way
        the decimal reads. The ratio is taken through single precision here for the same reason.
        """
        tag = hb.OTMetricsTag
        position = self._hb.get_metric_position_with_fallback
        ascent, descent, upem = STAND_IN_METRICS.get(self.face.family) or (
            position(tag.HORIZONTAL_ASCENDER),
            -position(tag.HORIZONTAL_DESCENDER),
            self._hb.face.upem,
        )

        def pixels(metric: int) -> int:
            ratio = struct.unpack("f", struct.pack("f", metric / upem))[0]
            return math.floor(ratio * self.size + 0.5)

        return pixels(ascent), pixels(descent)

    def _shape(self, text: str) -> list[tuple[int, float, float, float]]:
        """Each glyph of `text`: its id, its advance, and its offset, in pixels."""
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.direction = "ltr"
        buffer.script = "Latn"
        buffer.language = self.language
        # A browser turns the common ligatures off wherever letters are spaced (CSS Text 3, §9.2).
        features = {"liga": False, "clig": False} if self.letter_spacing else {}
        hb.shape(self._hb, buffer, features)
        glyphs = []
        for info, position in zip(buffer.glyph_infos, buffer.glyph_positions, strict=True):
            if info.codepoint == 0:
                raise TypefaceError(
                    f"the typeface {self.face.family!r} has no glyph for {text[info.cluster]!r} in {text!r}"
                )
            glyphs.append(
                (
                    info.codepoint,
                    position.x_advance * self._scale + self.letter_spacing,
                    position.x_offset * self._scale,
                    position.y_offset * self._scale,
                )
            )
        return glyphs

    def width(self, text: str) -> float:
        """The advance of `text`, with the spacing after its last letter, as a browser measures a line."""
        return sum(advance for _, advance, _, _ in self._shape(text))

    def outline(self, text: str, x: float, baseline: float) -> str:
        """`text` as SVG path data, its first glyph's origin at (x, baseline)."""
        parts: list[str] = []
        for glyph, advance, dx, dy in self._shape(text):
            pen = _Outline(x + dx, baseline - dy, self._scale)
            self._hb.draw_glyph_with_pen(glyph, pen)
            parts.extend(pen.parts)
            x += advance
        return "".join(parts)
