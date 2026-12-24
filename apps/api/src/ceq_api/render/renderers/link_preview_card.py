"""Link-preview card renderer: the 1200 x 630 picture an application draws when one of a brand's links is pasted.

WHERE THE LOOK COMES FROM
=========================
The look was chosen by MADFAM's owner on 2026-12-24 and is ruled in `internal-devops`
(`docs/brand/preview-cards.md`): the line that says what the product is, the product's name in its own typeface and
accent colour, a foot rail with the address and the parent line on a white sign, and the product's own isometric
scene on a hexagonal plinth. The company's own card carries its mark where a product carries its scene, and its
entity line where a product carries the parent line. Until this template, the cards were drawn by a headless browser
from an HTML page (`internal-devops`, `scripts/render-preview-cards.py`). This renderer draws the same card from the
same values with no browser: the job is fidelity to that card, not a new design.

HOW IT DRAWS
============
The card is composed as ONE SVG document and rasterised by resvg (the `resvg-py` wheel: a self-contained Rust
library, no system package, no browser, the same pixels on every platform):

- the layout is the HTML page's CSS, computed here: the same boxes, sizes, breakpoints and balanced line breaks;
- text is shaped by HarfBuzz and written as glyph outlines from typefaces bundled in `render/assets/fonts/`
  (:mod:`ceq_api.render.typeset`). Nothing is fetched while rendering;
- the scene is the vendored file `render/vendor/preview_card_scenes.py`, byte for byte the one `internal-devops`
  draws with. `render/vendor/VENDORED.json` holds its checksum and a test compares the two;
- a mark is the caller's SVG, checked and embedded (:mod:`ceq_api.render.svgmark`).

WHAT IT REFUSES (each a ``ValueError``, so the API answers 422)
===============================================================
Data outside the closed list of fields; a line that carries a number (a card carries no count or price) or that does
not fit; a mark that is not a self-contained SVG; a scene this template does not know, or a scene colour it does not
read; colours under the contrast floors of MADFAM's design language (4.5:1 for text on the ground, 3:1 for the
accent); a typeface that is not bundled.

Bump `version` whenever a pixel could move: this file, `typeset.py`, `svgmark.py`, the vendored scenes, a bundled
font, or the pinned `resvg-py` and `uharfbuzz` versions in `pyproject.toml`.
`tests/test_link_preview_card.py` pins the bytes of a set of cards and fails when they move without a bump.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass
from typing import Any

import resvg_py

from ceq_api.render import svgmark, typeset
from ceq_api.render.vendor import preview_card_scenes as scenes

WIDTH, HEIGHT = 1200, 630

# ── the page's CSS, as numbers ───────────────────────────────────────────────
MARGIN = 64  # left of the line, the name and the rail; right of the rail
LINE_TOP = 64
LINE_COLUMN = 640
LINE_HEIGHT = 1.06
LINE_SPACING = -0.03  # em
NAME_BOTTOM = 118  # from the card's bottom to the name's box
NAME_SPACING = -0.02  # em
SHARED_FACE = "'Figtree', sans-serif"
RAIL_HEIGHT = 88
RAIL_RULE = 4
RAIL_SIZE = 28
RAIL_GAP = 14
SIGN_MARK = 40
SIGN_GAP = 10
SIGN_BORDER = 2
SIGN_PADDING = (5, 14, 5, 8)  # top, right, bottom, left
SIGN_INK = "#111111"
SIGN_GROUND = "#FFFFFF"
SCENE_BOX = (686, 30, 484, 493)  # the scene: 30 from the top and the right, 484 wide
MARK_BOX = (744, 84, 372, 372)  # the company's own mark, where a product has its scene

# ── the manifest's rules ─────────────────────────────────────────────────────
#: A line longer than this does not fit three lines at the smallest size.
LINE_MAX = 68
LINE_ROWS = 3
#: A digit that is not part of a word («3D» is a word; «24 clients» is a count).
COUNT = re.compile(r"(?<![A-Za-z])\d+(?![A-Za-z])")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
LANGUAGE = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")
HOST = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
#: The contrast floors of MADFAM's design language (`ecosystem/brand/design-language.yaml`, `floors`).
FLOOR_TEXT = 4.5
FLOOR_ACCENT = 3.0

FIELDS = frozenset(
    {"name", "host", "lang", "line", "colours", "typeface", "scene", "mark_svg", "parent", "entity"}
)
COLOURS = ("ground", "ink", "soft", "accent")
#: What a scene reads besides its own colours: the card's four, and its place for a mark.
_CARD_KEYS = frozenset({*COLOURS, "on_accent", "logo"})


class _Probe(dict):  # type: ignore[type-arg]
    """A palette that answers any key and remembers which were asked: how a scene's own colours are learnt."""

    def __missing__(self, key: str) -> str:
        self[key] = "#808080"
        return "#808080"


def _scene_keys() -> dict[str, frozenset[str]]:
    found = {}
    for name, draw in scenes.SCENES.items():
        probe = _Probe()
        draw(probe)
        found[name] = frozenset(probe)
    return found


#: scene name -> every palette key its drawing reads. Learnt from the vendored file, so it cannot fall behind it.
SCENE_KEYS = _scene_keys()
_LOGO = re.compile(
    r'<image href="logos/[^"]*" x="([^"]+)" y="([^"]+)" width="([^"]+)" height="([^"]+)"/>'
)


# ── colour ───────────────────────────────────────────────────────────────────


def _channel(value: int) -> float:
    c = value / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(colour: str) -> float:
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# ── the data ─────────────────────────────────────────────────────────────────


def _closed(
    where: str, data: Any, allowed: frozenset[str] | set[str], required: tuple[str, ...] = ()
) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError(f"{where} must be an object")
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        raise ValueError(
            f"{where} carries {', '.join(repr(key) for key in unknown)}, outside the closed list of fields "
            f"({', '.join(sorted(allowed))})"
        )
    for key in required:
        if data.get(key) in (None, "", {}):
            raise ValueError(f"{where}.{key} is required")
    return data


def _text(where: str, value: Any, longest: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where} must be a line of text")
    text = " ".join(value.split())
    if len(text) > longest:
        raise ValueError(f"{where} has {len(text)} characters, more than {longest}")
    if any(ord(character) < 32 for character in text):
        raise ValueError(f"{where} carries a control character")
    return text


def _colour(where: str, value: Any) -> str:
    if not isinstance(value, str) or not HEX.match(value):
        raise ValueError(f"{where} is not a six-digit hex colour: {value!r}")
    return value


@dataclass(frozen=True)
class Parent:
    """The parent line of a product's card: «Hecho por» and a white sign with the parent's mark and name."""

    line: str
    name: str
    mark_svg: str


@dataclass(frozen=True)
class Entity:
    """The entity line of the company's own card."""

    name: str
    place: str


@dataclass(frozen=True)
class CardData:
    name: str
    host: str
    lang: str
    line: str
    ground: str
    ink: str
    soft: str
    accent: str
    face: str
    weight: int
    scene: str | None
    scene_colours: dict[str, str]
    mark_svg: str | None
    parent: Parent | None
    entity: Entity | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CardData:
        _closed("card", data, FIELDS, ("name", "host", "lang", "line", "colours", "typeface"))
        name = _text("card.name", data["name"], 40)
        host = data["host"]
        if not isinstance(host, str) or not HOST.match(host) or len(host) > 60:
            raise ValueError(f"card.host is not a host name: {host!r}")
        lang = data["lang"]
        if not isinstance(lang, str) or not LANGUAGE.match(lang):
            raise ValueError(f"card.lang is not a language tag: {lang!r}")
        line = _text("card.line", data["line"], LINE_MAX)
        if COUNT.search(line):
            raise ValueError("card.line carries a number; a card carries no count or price")

        colours = _closed("card.colours", data["colours"], set(COLOURS), COLOURS)
        ground, ink, soft, accent = (
            _colour(f"card.colours.{key}", colours[key]) for key in COLOURS
        )
        for label, colour, floor in (
            ("ink", ink, FLOOR_TEXT),
            ("soft", soft, FLOOR_TEXT),
            ("accent", accent, FLOOR_ACCENT),
        ):
            ratio = contrast(colour, ground)
            if ratio < floor:
                raise ValueError(
                    f"card.colours.{label} on the ground is {ratio:.2f}:1, under the floor of {floor}:1"
                )

        typeface = _closed("card.typeface", data["typeface"], {"face", "weight"}, ("face",))
        face = _text("card.typeface.face", typeface["face"], 120)
        weight = typeface.get("weight", 700)
        if isinstance(weight, bool) or not isinstance(weight, int) or not 100 <= weight <= 900:
            raise ValueError(f"card.typeface.weight is not a weight from 100 to 900: {weight!r}")

        mark_svg = data.get("mark_svg")
        if mark_svg is not None:
            svgmark.parse(mark_svg)
        scene_name, scene_colours, parent, entity = None, {}, None, None
        if data.get("scene") is not None:
            scene = _closed("card.scene", data["scene"], {"name", "colours"}, ("name",))
            scene_name = scene["name"]
            if scene_name not in scenes.SCENES:
                raise ValueError(
                    f"card.scene.name names no scene this template knows: {scene_name!r}; "
                    f"known: {', '.join(sorted(scenes.SCENES))}"
                )
            own = SCENE_KEYS[scene_name] - _CARD_KEYS
            scene_colours = dict(
                _closed(
                    f"card.scene.colours (scene {scene_name!r})",
                    scene.get("colours") or {},
                    own,
                    tuple(sorted(own)),
                )
            )
            for key, value in scene_colours.items():
                _colour(f"card.scene.colours.{key}", value)
            takes_mark = "logo" in SCENE_KEYS[scene_name]
            if takes_mark and mark_svg is None:
                raise ValueError(
                    f"the scene {scene_name!r} holds the product's mark; card.mark_svg is required"
                )
            if not takes_mark and mark_svg is not None:
                raise ValueError(
                    f"the scene {scene_name!r} has no place for a mark; leave card.mark_svg out"
                )
            if data.get("entity") is not None:
                raise ValueError(
                    "card.entity is the company's own card's; a card with a scene carries card.parent"
                )
            given = _closed(
                "card.parent",
                data.get("parent"),
                {"line", "name", "mark_svg"},
                ("line", "name", "mark_svg"),
            )
            svgmark.parse(given["mark_svg"])
            parent = Parent(
                _text("card.parent.line", given["line"], 24),
                _text("card.parent.name", given["name"], 40),
                given["mark_svg"],
            )
        else:
            if mark_svg is None:
                raise ValueError(
                    "a card carries a scene, or the company's own mark in card.mark_svg"
                )
            if data.get("parent") is not None:
                raise ValueError(
                    "card.parent is a product's card's; the company's own card carries card.entity"
                )
            given = _closed("card.entity", data.get("entity"), {"name", "place"}, ("name", "place"))
            entity = Entity(
                _text("card.entity.name", given["name"], 48),
                _text("card.entity.place", given["place"], 40),
            )
        return cls(
            name,
            host,
            lang,
            line,
            ground,
            ink,
            soft,
            accent,
            face,
            weight,
            scene_name,
            scene_colours,
            mark_svg,
            parent,
            entity,
        )


# ── layout ───────────────────────────────────────────────────────────────────


def line_size(line: str) -> int:
    n = len(line)
    return 88 if n <= 24 else 76 if n <= 36 else 64 if n <= 50 else 56 if n <= 58 else 50


def name_size(name: str) -> int:
    return 84 if len(name) <= 9 else 72 if len(name) <= 13 else 60


def _pieces(text: str) -> list[tuple[str, bool]]:
    """The pieces a line may be broken between, each with whether a space follows it: words, and the halves of a
    hyphenated word."""
    pieces: list[tuple[str, bool]] = []
    for word in text.split(" "):
        parts = re.split(r"(?<=[A-Za-zÀ-ÿ][-‐])(?=[A-Za-zÀ-ÿ])", word)
        pieces.extend((part, False) for part in parts[:-1])
        pieces.append((parts[-1], True))
    return pieces


def _join(pieces: list[tuple[str, bool]]) -> str:
    return "".join(piece + (" " if space else "") for piece, space in pieces).rstrip(" ")


def _greedy(pieces: list[tuple[str, bool]], setter: typeset.Setter, available: float) -> list[str]:
    rows: list[str] = []
    start = 0
    while start < len(pieces):
        end = start + 1
        while end < len(pieces) and setter.width(_join(pieces[start : end + 1])) <= available:
            end += 1
        rows.append(_join(pieces[start:end]))
        start = end
    return rows


def balanced(text: str, setter: typeset.Setter, column: float) -> list[str]:
    """The rows of `text` in `column`, balanced as a browser draws CSS `text-wrap: balance`.

    The number of rows is what a first-fit break needs in the full column. Among every way to break the text into
    that many rows that all fit, the one whose rows are nearest to the same width is taken: the least sum of the
    squares of each row's distance from the text's width shared out between the rows. This is what Chrome's
    score-based line breaker does, and it reproduces the rows of every card the owner chose.
    """
    pieces = _pieces(text)
    count = len(_greedy(pieces, setter, column))
    if count == 1:
        return [_join(pieces)]
    if count > LINE_ROWS:
        # More rows than a card has room for: the caller refuses it, so the ways to break it are not weighed.
        return _greedy(pieces, setter, column)
    target = setter.width(_join(pieces)) / count
    best: tuple[float, list[str]] | None = None
    for cuts in itertools.combinations(range(1, len(pieces)), count - 1):
        edges = (0, *cuts, len(pieces))
        rows = [_join(pieces[edges[index] : edges[index + 1]]) for index in range(count)]
        widths = [setter.width(row) for row in rows]
        if max(widths) > column:
            continue
        cost = sum((width - target) ** 2 for width in widths)
        if best is None or cost < best[0]:
            best = (cost, rows)
    return best[1] if best else _greedy(pieces, setter, column)


def _half_up(value: float) -> int:
    return math.floor(value + 0.5)


def _baseline(top: float, box: float, setter: typeset.Setter) -> float:
    """Where a browser puts the baseline of a line box `box` high whose top is at `top`.

    Chrome rounds a font's ascent and descent to whole pixels, shares what is left of the line height above and
    below (the upper half rounded down), and draws the text on a whole pixel. The three steps are kept because each
    moves a row by up to a pixel; they were checked against every row of the cards the owner chose.
    """
    ascent, descent = setter.rounded
    return float(_half_up(top + math.floor((box - (ascent + descent)) / 2) + ascent))


def _path(outline: str, fill: str) -> str:
    return f'<path d="{outline}" fill="{fill}"/>' if outline else ""


class LinkPreviewCardRenderer:
    """SVG-composed, resvg-rasterised link-preview card: 1200 x 630 PNG."""

    template = "link-preview-card"
    version = "1"
    content_type = "image/png"
    extension = "png"

    def typefaces(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """The bundled files this card's type is set with, for the render's record."""
        card = CardData.from_dict(data)
        name = typeset.resolve(card.face, card.weight, name_size(card.name))
        shared = [typeset.resolve(SHARED_FACE, weight, RAIL_SIZE) for weight in (500, 600)]
        rows = [("name", name), ("line, address and sign", shared[1]), ("rail", shared[0])]
        return [
            {
                "role": role,
                "asked": face.asked,
                "weight_asked": face.weight_asked,
                "family": face.family,
                "weight": face.weight,
                "file": face.file,
                "substituted": face.substituted,
            }
            for role, face in rows
        ]

    def svg(self, data: dict[str, Any]) -> str:
        """The whole card as one SVG document."""
        card = CardData.from_dict(data)
        n = typeset.number
        parts = [f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{card.ground}"/>']

        # The line: balanced rows, top left.
        size = line_size(card.line)
        line = typeset.Setter(
            typeset.resolve(SHARED_FACE, 600, size), size, card.lang, LINE_SPACING * size
        )
        rows = balanced(card.line, line, LINE_COLUMN)
        if len(rows) > LINE_ROWS or any(line.width(row) > LINE_COLUMN for row in rows):
            raise ValueError(f"card.line does not fit its column in {LINE_ROWS} rows")
        row_height = LINE_HEIGHT * size
        for index, row in enumerate(rows):
            parts.append(
                _path(
                    line.outline(
                        row, MARGIN, _baseline(LINE_TOP + index * row_height, row_height, line)
                    ),
                    card.ink,
                )
            )

        # The name: the product's own typeface and accent, bottom left.
        size = name_size(card.name)
        name = typeset.Setter(
            typeset.resolve(card.face, card.weight, size), size, card.lang, NAME_SPACING * size
        )
        if MARGIN + name.width(card.name) > SCENE_BOX[0]:
            raise ValueError("card.name is too wide for its column in this typeface")
        parts.append(
            _path(
                name.outline(card.name, MARGIN, _baseline(HEIGHT - NAME_BOTTOM - size, size, name)),
                card.accent,
            )
        )

        # The art: the product's scene, or the company's own mark.
        if card.scene:
            palette = {
                **dict(zip(COLOURS, (card.ground, card.ink, card.soft, card.accent), strict=True)),
                **card.scene_colours,
                "logo": "mark",
            }
            x, y, width, height = SCENE_BOX
            art = scenes.draw(card.scene, palette, width).replace(
                'class="scene" ', f'x="{x}" y="{y}" ', 1
            )
            art = art.replace(' aria-hidden="true"', "", 1)
            if card.mark_svg is not None:
                mark_svg = card.mark_svg
                art = _LOGO.sub(
                    lambda m: svgmark.embed(
                        mark_svg, *(float(m.group(i)) for i in (1, 2, 3, 4)), "product-", card.lang
                    ),
                    art,
                )
            parts.append(art)
        elif card.mark_svg is not None:
            parts.append(svgmark.embed(card.mark_svg, *MARK_BOX, "mark-", card.lang))

        # The foot rail: a rule, the address on the left, the parent or the entity line on the right.
        rail_top = HEIGHT - RAIL_HEIGHT
        rule = "#111111" if luminance(card.ground) > 0.4 else card.soft
        parts.append(f'<rect y="{rail_top}" width="{WIDTH}" height="{RAIL_RULE}" fill="{rule}"/>')
        middle = rail_top + RAIL_RULE + (RAIL_HEIGHT - RAIL_RULE) / 2
        medium = typeset.Setter(typeset.resolve(SHARED_FACE, 500, RAIL_SIZE), RAIL_SIZE, card.lang)
        strong = typeset.Setter(typeset.resolve(SHARED_FACE, 600, RAIL_SIZE), RAIL_SIZE, card.lang)
        text_box = sum(strong.rounded) + _half_up(strong.metrics.line_gap)
        baseline = _baseline(middle - text_box / 2, text_box, strong)
        parts.append(_path(strong.outline(card.host, MARGIN, baseline), card.ink))
        right = WIDTH - MARGIN
        if card.parent:
            mark_width, mark_height = svgmark.size(card.parent.mark_svg)
            mark_width = SIGN_MARK * mark_width / mark_height
            top, pad_right, bottom, pad_left = SIGN_PADDING
            sign_width = (
                2 * SIGN_BORDER
                + pad_left
                + mark_width
                + SIGN_GAP
                + strong.width(card.parent.name)
                + pad_right
            )
            sign_height = 2 * SIGN_BORDER + top + SIGN_MARK + bottom
            sign_x, sign_y = right - sign_width, middle - sign_height / 2
            made_x = sign_x - RAIL_GAP - medium.width(card.parent.line)
            parts.append(_path(medium.outline(card.parent.line, made_x, baseline), card.soft))
            # A browser paints a box's border and a picture on whole pixels, and text where it falls.
            edge = _half_up(sign_x)
            parts.append(
                f'<rect x="{n(edge + SIGN_BORDER / 2)}" y="{n(sign_y + SIGN_BORDER / 2)}" '
                f'width="{n(right - edge - SIGN_BORDER)}" height="{n(sign_height - SIGN_BORDER)}" rx="7" '
                f'fill="{SIGN_GROUND}" stroke="{SIGN_INK}" stroke-width="{SIGN_BORDER}"/>'
            )
            mark_x = sign_x + SIGN_BORDER + pad_left
            mark_left, mark_right = _half_up(mark_x), _half_up(mark_x + mark_width)
            parts.append(
                svgmark.embed(
                    card.parent.mark_svg,
                    mark_left,
                    sign_y + SIGN_BORDER + top,
                    mark_right - mark_left,
                    SIGN_MARK,
                    "parent-",
                    card.lang,
                )
            )
            parts.append(
                _path(
                    strong.outline(card.parent.name, mark_x + mark_width + SIGN_GAP, baseline),
                    SIGN_INK,
                )
            )
        elif card.entity:
            place = "· " + card.entity.place
            place_x = right - medium.width(place)
            parts.append(_path(medium.outline(place, place_x, baseline), card.soft))
            entity_x = place_x - RAIL_GAP - strong.width(card.entity.name)
            parts.append(_path(strong.outline(card.entity.name, entity_x, baseline), card.ink))

        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
            f'viewBox="0 0 {WIDTH} {HEIGHT}">{"".join(parts)}</svg>'
        )

    def render(self, data: dict[str, Any]) -> bytes:
        return bytes(
            resvg_py.svg_to_bytes(
                svg_string=self.svg(data), skip_system_fonts=True, width=WIDTH, height=HEIGHT
            )
        )
