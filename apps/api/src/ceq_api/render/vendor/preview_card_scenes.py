"""The isometric scene of each product's link-preview card (docs/brand/preview-cards.md).

Owner, 2026-12-24: «every one of our platforms should have its own isometric scene on a hexagonal plinth, not just a
mere cube. The exception is madfam.io with our company's logo», and «the scene itself should contain the logo, if
the platform itself has one».

The drawing language is the company site's Garden Block (madfam-site `apps/web/scripts/garden/draw.mjs`): everything
stands on an isometric hexagonal tile, seen from the mark's angle, outlined in the mark's thick rounded black line.
The helpers below are that file's, ported so this repository can draw without the site's toolchain: `hexagon`,
`prism`, `on_face`, `arch`, `leaf` and `bar` keep its geometry (a flat hexagon squashed by 1/sqrt(3)). Colours are
each product's own, passed in; nothing here chooses one.

A scene is a function `scene(p) -> str` that returns SVG drawn around the plinth's centre at (0, 0), inside
`VIEW`. `p` is the card's palette: `accent`, `ground`, `ink`, `soft`, `on_accent`, plus what a card sets under
`scene:` in the manifest.
"""

from __future__ import annotations

import math
from typing import Callable

LINE = "#111111"
SQUASH = 1 / math.sqrt(3)
#: The box every scene is drawn in: min-x, min-y, width, height, around the plinth's centre.
VIEW = (-212, -292, 424, 432)
PLINTH_R = 190
PLINTH_DEPTH = 44

Point = tuple[float, float]


def n(value: float) -> str:
    return f"{round(value * 10) / 10:g}"


def at(point: Point) -> str:
    return f"{n(point[0])} {n(point[1])}"


def path(d: str, fill: str = "none", width: float = 6, stroke: str = LINE, extra: str = "") -> str:
    return f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{n(width)}"{extra}/>'


def polygon(points: list[Point], fill: str, width: float = 6) -> str:
    return path("M" + "L".join(at(p) for p in points) + "Z", fill, width)


def circle(x: float, y: float, r: float, fill: str, width: float = 5) -> str:
    stroke = f' stroke="{LINE}" stroke-width="{n(width)}"' if width else ""
    return f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(r)}" fill="{fill}"{stroke}/>'


def ellipse(x: float, y: float, r: float, fill: str, width: float = 5) -> str:
    stroke = f' stroke="{LINE}" stroke-width="{n(width)}"' if width else ""
    return f'<ellipse cx="{n(x)}" cy="{n(y)}" rx="{n(r)}" ry="{n(r * SQUASH)}" fill="{fill}"{stroke}/>'


def bar(d: str, fill: str) -> str:
    """A round bar with the outline of everything else, so it reads on any ground."""
    return path(d, "none", 13) + path(d, "none", 5, fill)


def hexagon(x: float, y: float, r: float, z: float = 0) -> list[Point]:
    """The six corners of a hexagon of radius `r` on the ground, lifted by `z`."""
    return [(x + r * math.cos(k * math.pi / 3), y + r * math.sin(k * math.pi / 3) * SQUASH - z) for k in range(6)]


def prism(x: float, y: float, r: float, height: float, faces: list[str], top: str, width: float = 6, z: float = 0) -> str:
    """A hexagonal prism: its left, front and right faces, then its top."""
    low, high = hexagon(x, y, r, z), hexagon(x, y, r, z + height)
    return (
        polygon([high[3], high[2], low[2], low[3]], faces[0], width)
        + polygon([high[2], high[1], low[1], low[2]], faces[1], width)
        + polygon([high[1], high[0], low[0], low[1]], faces[2], width)
        + polygon(high, top, width)
    )


FACE_CORNERS = ((3, 2), (2, 1), (1, 0))


def on_face(x: float, y: float, r: float, height: float, face: int, z: float = 0) -> Callable[[float, float], Point]:
    """Maps a point of a 100 x 100 square onto one face of a prism."""
    high = hexagon(x, y, r, z + height)
    start, end = (high[corner] for corner in FACE_CORNERS[face])

    def mapped(u: float, v: float) -> Point:
        return (start[0] + (end[0] - start[0]) * u / 100, start[1] + (end[1] - start[1]) * u / 100 + height * v / 100)

    return mapped


def arch(face: Callable[[float, float], Point], u: float, w: float, v: float, h: float, fill: str, width: float = 4) -> str:
    """An arched opening, `w` wide and `h` high, its top left at (u, v) of a face."""

    def p(a: float, b: float) -> str:
        return at(face(a, b))

    return path(
        f"M{p(u, v + h)}L{p(u, v + w * 0.6)}C{p(u, v + w * 0.12)} {p(u + w * 0.22, v)} {p(u + w / 2, v)}"
        f"C{p(u + w * 0.78, v)} {p(u + w, v + w * 0.12)} {p(u + w, v + w * 0.6)}L{p(u + w, v + h)}Z",
        fill,
        width,
    )


def leaf(x: float, y: float, length: float, a: float, spread: float = 0.26) -> str:
    """A pointed leaf from (x, y), `length` long, at angle `a`."""
    tip = (x + length * math.cos(a), y + length * math.sin(a))
    middle = (x + length * 0.45 * math.cos(a), y + length * 0.45 * math.sin(a))
    side = (math.cos(a + math.pi / 2) * length * spread, math.sin(a + math.pi / 2) * length * spread)
    return (
        f"M{at((x, y))}Q{at((middle[0] + side[0], middle[1] + side[1]))} {at(tip)}"
        f"Q{at((middle[0] - side[0], middle[1] - side[1]))} {at((x, y))}Z"
    )


def shade(colour: str, towards_black: float) -> str:
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return "#{:02x}{:02x}{:02x}".format(*(round(c * (1 - towards_black)) for c in (r, g, b)))


def tint(colour: str, towards_white: float) -> str:
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return "#{:02x}{:02x}{:02x}".format(*(round(c + (255 - c) * towards_white) for c in (r, g, b)))


def three(colour: str) -> list[str]:
    """A colour as the three faces of a prism: lit, front, shaded."""
    return [colour, shade(colour, 0.14), shade(colour, 0.28)]


def plinth(top: str, side: str) -> str:
    """The hexagonal plinth every scene stands on: a tile whose top is at the ground."""
    return prism(0, 0, PLINTH_R, PLINTH_DEPTH, three(side), top, 8, -PLINTH_DEPTH)


def ground(x: float, y: float) -> Point:
    """A point of the plinth's top, from flat coordinates (x right, y towards the viewer)."""
    return (x, y * SQUASH)


def sign(x: float, y: float, w: float, h: float, fill: str, inner: str = "") -> str:
    """An upright rounded sign facing the viewer, its bottom centre at (x, y)."""
    return (
        f'<rect x="{n(x - w / 2)}" y="{n(y - h)}" width="{n(w)}" height="{n(h)}" rx="8" fill="{fill}" '
        f'stroke="{LINE}" stroke-width="5"/>' + inner
    )


def letter(x: float, y: float, text: str, size: float, fill: str, family: str, weight: int = 700) -> str:
    return (
        f'<text x="{n(x)}" y="{n(y)}" text-anchor="middle" dominant-baseline="central" font-family="{family}" '
        f'font-weight="{weight}" font-size="{n(size)}" fill="{fill}">{text}</text>'
    )


# ── scenes ───────────────────────────────────────────────────────────────────


def nauta(p: dict) -> str:
    """A harbour light on the water, flying the «N» signal flag that is Nauta's mark."""
    sea, action, gold, white = p["sea"], p["accent"], p["gold"], "#FFFFFF"
    s = plinth(action, sea)
    # Two swells on the water.
    for dx, dy, r in ((-96, 52, 34), (88, 64, 28)):
        gx, gy = ground(dx, dy)
        s += path(f"M{n(gx - r)} {n(gy)}q{n(r / 2)} {n(-10)} {n(r)} 0t{n(r)} 0", "none", 5, white)
    # The rock, the tower, the gallery, the lantern and its cap.
    s += prism(-34, 6, 92, 16, three(tint(sea, 0.55)), tint(sea, 0.68))
    s += prism(-34, 6, 58, 132, three(white), white, 6, 16)
    front = on_face(-34, 6, 58, 132, 1, 16)
    s += arch(front, 32, 36, 52, 48, sea)
    s += path(f"M{at(on_face(-34, 6, 58, 132, 0, 16)(0, 34))}L{at(on_face(-34, 6, 58, 132, 0, 16)(100, 34))}"
              f"L{at(front(100, 34))}L{at(on_face(-34, 6, 58, 132, 2, 16)(100, 34))}", "none", 12, action)
    s += prism(-34, 6, 70, 12, three(gold), gold, 6, 148)
    s += prism(-34, 6, 40, 44, three("#FFE9A8"), "#FFE9A8", 6, 160)
    s += prism(-34, 6, 50, 10, three(sea), tint(sea, 0.15), 6, 204)
    s += path(f"M{n(-34)} {n(6 - 214)}v-18") + circle(-34, 6 - 240, 9, gold)
    # The mast and the flag: four by four, blue and white, the letter N in the signal code.
    mx, my = ground(112, -22)
    s += bar(f"M{n(mx)} {n(my)}V{n(my - 226)}", gold)
    size, left, top = 84, mx + 8, my - 222
    cell = size / 4
    cells = "".join(
        f'<rect x="{n(left + col * cell)}" y="{n(top + row * cell)}" width="{n(cell)}" height="{n(cell)}" '
        f'fill="{action if (row + col) % 2 == 0 else white}"/>'
        for row in range(4)
        for col in range(4)
    )
    s += cells + f'<rect x="{n(left)}" y="{n(top)}" width="{n(size)}" height="{n(size)}" rx="3" fill="none" stroke="{LINE}" stroke-width="5"/>'
    return s


def tezca(p: dict) -> str:
    """The obsidian mirror the product is named after (tezcatl), on a stepped stone, between two pillars."""
    accent, stone, obsidian, gold = p["accent"], p["stone"], p["obsidian"], p["gold"]
    s = plinth(tint(stone, 0.35), shade(stone, 0.45))
    for x in (-118, 118):
        gx, gy = ground(x, -30)
        s += prism(gx, gy, 26, 104, three(stone), tint(stone, 0.4), 5)
        s += prism(gx, gy, 32, 12, three(accent), accent, 5, 104)
    s += prism(0, 18, 104, 22, three(stone), tint(stone, 0.4))
    s += prism(0, 18, 74, 22, three(tint(stone, 0.25)), tint(stone, 0.55), 6, 22)
    # The mirror: a polished black disc in a gold rim, with one glint.
    cx, cy, r = 0, 18 - 44 - 96, 92
    s += path(f"M{n(cx)} {n(18 - 44)}V{n(cy + r - 6)}", "none", 16) + path(f"M{n(cx)} {n(18 - 44)}V{n(cy + r - 6)}", "none", 7, gold)
    s += circle(cx, cy, r, gold, 6) + circle(cx, cy, r - 16, obsidian, 5)
    s += path(f"M{n(cx - 46)} {n(cy - 22)}A58 58 0 0 1 {n(cx - 6)} {n(cy - 56)}", "none", 9, tint(accent, 0.35),
              ' stroke-linecap="round"')
    return s


def enclii(p: dict) -> str:
    """A railway signal box beside its track, with the signal showing clear: «The Signal Box»."""
    signal, wall, glass, steel = p["accent"], p["wall"], p["glass"], p["steel"]
    s = plinth(p["bed"], shade(p["bed"], 0.18))
    # The track: two rails and their sleepers, across the plinth.
    for t in range(-3, 4):
        a, b = ground(-70 + t * 34, 96 - t * 6), ground(-34 + t * 34, 132 - t * 6)
        s += path(f"M{at(a)}L{at(b)}", "none", 9, steel, ' stroke-linecap="round"')
    for off in (0, 30):
        a, b = ground(-176, 118 + off - 6), ground(150, 62 + off - 6)
        s += path(f"M{at(a)}L{at(b)}", "none", 5, tint(steel, 0.5), ' stroke-linecap="round"')
    # The box: a brick base, a glazed cabin that oversails it, a flat roof.
    x, y = -40, -16
    s += prism(x, y, 66, 74, three(wall), wall)
    s += arch(on_face(x, y, 66, 74, 1), 34, 32, 36, 64, shade(wall, 0.55))
    s += prism(x, y, 86, 58, three(glass), glass, 6, 74)
    for face in (0, 1, 2):
        m = on_face(x, y, 86, 58, face, 74)
        for u in (10, 55):
            s += polygon([m(u, 20), m(u + 35, 20), m(u + 35, 78), m(u, 78)], signal if face == 1 else tint(signal, 0.45), 4)
    s += prism(x, y, 100, 10, three(steel), tint(steel, 0.3), 6, 132)
    # The signal: a post, its arm lowered, the green lamp lit.
    px, py = ground(128, 8)
    s += bar(f"M{n(px)} {n(py)}V{n(py - 236)}", steel)
    s += path(f"M{n(px)} {n(py - 218)}L{n(px - 78)} {n(py - 176)}", "none", 26) + path(
        f"M{n(px)} {n(py - 218)}L{n(px - 78)} {n(py - 176)}", "none", 16, "#FFFFFF", ' stroke-linecap="round"')
    s += circle(px, py - 150, 15, signal, 5) + circle(px, py - 112, 15, shade(wall, 0.5), 5)
    return s


def logo(x: float, y: float, size: float, href: str, post: float = 0, steel: str = "#8A9CA6") -> str:
    """The product's own logo as an upright sign, its bottom centre at (x, y), on a post `post` high."""
    s = bar(f"M{n(x)} {n(y)}V{n(y - post)}", steel) if post else ""
    top = y - post - size
    return (
        s
        + f'<image href="logos/{href}" x="{n(x - size / 2)}" y="{n(top)}" width="{n(size)}" height="{n(size)}"/>'
        + f'<rect x="{n(x - size / 2)}" y="{n(top)}" width="{n(size)}" height="{n(size)}" rx="{n(size * 0.23)}" '
        f'fill="none" stroke="{LINE}" stroke-width="5"/>'
    )


def coins(x: float, y: float, count: int, gold: str) -> str:
    """A stack of `count` coins standing at (x, y)."""
    s = ""
    for i in range(count):
        top = y - i * 12
        s += path(f"M{n(x - 30)} {n(top)}v-12M{n(x + 30)} {n(top)}v-12", "none", 5)
        s += ellipse(x, top, 30, shade(gold, 0.2)) + ellipse(x, top - 12, 30, gold)
    return s


def avala(p: dict) -> str:
    """A certificate with its seal on a lectern: the evidence in order, with Avala's mark beside it."""
    blue, paper, gold = p["accent"], "#FFFFFF", p["gold"]
    s = plinth(tint(blue, 0.82), shade(blue, 0.35))
    s += prism(-30, 20, 96, 20, three(tint(blue, 0.55)), tint(blue, 0.7))
    s += prism(-30, 20, 64, 62, three(blue), tint(blue, 0.2), 6, 20)
    # The certificate, upright: three lines of text, a seal and its two ribbons.
    x, y, w, h = -30, 20 - 82, 150, 176
    s += f'<rect x="{n(x - w / 2)}" y="{n(y - h)}" width="{n(w)}" height="{n(h)}" rx="8" fill="{paper}" stroke="{LINE}" stroke-width="6"/>'
    for i, length in enumerate((96, 110, 70)):
        ly = y - h + 34 + i * 24
        s += path(f"M{n(x - w / 2 + 20)} {n(ly)}h{length}", "none", 8, tint(blue, 0.45))
    sx, sy = x + 30, y - 46
    s += path(f"M{n(sx - 12)} {n(sy + 14)}l-8 34 20-12 20 12-8-34", shade(gold, 0.25), 4.5)
    s += circle(sx, sy, 24, gold, 5) + path(f"M{n(sx - 10)} {n(sy)}l7 8 13-15", "none", 6, paper)
    s += logo(*ground(126, 26), 82, p["logo"], 96)
    return s


def dhanam(p: dict) -> str:
    """Stacks of coins that rise, and something growing on the tallest: budget and wealth."""
    emerald, gold, terra = p["accent"], p["gold"], p["terracotta"]
    s = plinth(tint(emerald, 0.8), shade(emerald, 0.25))
    for x, y, count in ((-104, -6, 3), (-24, 10, 6), (64, 26, 10)):
        s += coins(*ground(x, y), count, gold)
    tx, ty = ground(64, 26)
    top = ty - 10 * 12 - 12
    s += path(f"M{n(tx)} {n(top)}c-4 -26 6 -40 0 -64", "none", 8, emerald)
    s += path(leaf(tx, top - 26, 46, -2.5), emerald, 4) + path(leaf(tx, top - 44, 50, -0.6), tint(emerald, 0.25), 4)
    s += path(leaf(tx, top - 62, 40, -1.6), emerald, 4)
    px, py = ground(-128, 70)
    s += prism(px, py, 30, 34, three(terra), tint(terra, 0.2), 5)
    return s


def janua(p: dict) -> str:
    """A gatehouse with its door open: janua is the Latin for door."""
    blue, cyan, wall = p["accent"], p["cyan"], p["wall"]
    s = plinth(tint(blue, 0.85), shade(blue, 0.4))
    path_a, path_b = ground(-26, 150), ground(26, 150)
    door_l, door_r = on_face(0, -4, 104, 150, 1)(30, 100), on_face(0, -4, 104, 150, 1)(70, 100)
    s += polygon([door_l, door_r, path_b, path_a], tint(blue, 0.55), 5)
    s += prism(0, -4, 104, 150, three(wall), wall)
    front = on_face(0, -4, 104, 150, 1)
    s += arch(front, 26, 48, 30, 70, blue, 6)
    s += path(f"M{at(front(50, 30))}L{at(front(50, 100))}", "none", 4, tint(blue, 0.5))
    for face in (0, 2):
        m = on_face(0, -4, 104, 150, face)
        s += arch(m, 34, 32, 28, 40, cyan)
    s += prism(0, -4, 116, 16, three(blue), tint(blue, 0.2), 6, 150)
    s += prism(0, -4, 62, 34, three(wall), wall, 6, 166)
    s += prism(0, -4, 72, 12, three(cyan), tint(cyan, 0.3), 6, 200)
    s += path(f"M0 {n(-4 - 212)}v-20") + circle(0, -4 - 240, 9, cyan)
    return s


def phynd(p: dict) -> str:
    """A stall with a map pin on its counter and a pointer beside it: the physical and the digital."""
    blue, violet, rose, wall = p["blue"], p["accent"], p["rose"], "#FFFFFF"
    s = plinth(tint(violet, 0.84), shade(violet, 0.45))
    x, y, floor, height = -16, 0, 22, 92
    low, high = hexagon(x, y, 88, floor), hexagon(x, y, 88, floor + height)
    eaves, apex = hexagon(x, y, 118, floor + height - 2), (x, y - floor - height - 62)

    def post(i: int) -> str:
        return path(f"M{at(low[i])}L{at(high[i])}", "none", 9)

    def bend(q: Point) -> Point:
        return (x + (q[0] - x) * 0.36, apex[1] + (q[1] - apex[1]) * 0.66)

    def roof(i: int, j: int, fill: str) -> str:
        a, b = eaves[i], eaves[j]
        return path(
            f"M{at(a)}Q{at(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + 22))} {at(b)}Q{at(bend(b))} {at(apex)}Q{at(bend(a))} {at(a)}Z",
            fill,
        )

    s += prism(x, y, 104, floor, three(wall), wall) + post(4) + post(5)
    s += post(3) + post(0) + post(2) + post(1)
    s += roof(3, 4, blue) + roof(4, 5, blue) + roof(5, 0, violet) + roof(3, 2, blue) + roof(2, 1, violet) + roof(1, 0, rose)
    s += path(f"M{at(apex)}v-14") + circle(x, apex[1] - 22, 9, rose)
    # The pin, standing in front of the stall.
    px, py = ground(-124, 86)
    s += path(f"M{n(px)} {n(py)}C{n(px - 46)} {n(py - 46)} {n(px - 34)} {n(py - 96)} {n(px)} {n(py - 96)}"
              f"C{n(px + 34)} {n(py - 96)} {n(px + 46)} {n(py - 46)} {n(px)} {n(py)}Z", rose, 6)
    s += circle(px, py - 62, 13, wall, 5)
    # The pointer.
    cx, cy = ground(132, 96)
    s += path(f"M{n(cx)} {n(cy - 70)}l0 62 16-14 12 26 14-6-12-26 22 0Z", wall, 6)
    return s


def primavera3d(p: dict) -> str:
    """A printer's frame laying down a flower, layer on layer: fabrication, and the spring in the name."""
    blue, light, steel = p["accent"], p["light"], p["steel"]
    s = plinth(p["bed"], shade(p["bed"], 0.18))
    x, y, floor, height = 0, 0, 14, 196
    low, high = hexagon(x, y, 120, floor), hexagon(x, y, 120, floor + height)

    def post(i: int) -> str:
        return f"M{at(low[i])}L{at(high[i])}"

    def beam(*corners: int) -> str:
        return "M" + "L".join(at(high[i]) for i in corners)

    s += prism(x, y, 134, floor, three(steel), tint(steel, 0.25))
    s += bar(post(4) + post(5) + beam(3, 4, 5, 0), steel)
    # The print: four layers and the flower they are becoming.
    for i, r in enumerate((58, 50, 42, 34)):
        s += prism(x, y + 8, r, 12, three(blue), tint(blue, 0.25), 5, floor + i * 12)
    fy = y + 8 - floor - 48
    for k in range(6):
        s += path(leaf(x, fy - 6, 34, -math.pi / 2 + (k - 2.5) * 0.52, 0.34), light if k % 2 else tint(blue, 0.45), 4)
    s += circle(x, fy - 8, 9, p["sun"], 4)
    # The carriage across the top, and the nozzle.
    mid_l = ((high[3][0] + high[4][0]) / 2, (high[3][1] + high[4][1]) / 2)
    mid_r = ((high[0][0] + high[1][0]) / 2, (high[0][1] + high[1][1]) / 2)
    s += bar(f"M{at(mid_l)}L{at(mid_r)}", light)
    nx, ny = x, (mid_l[1] + mid_r[1]) / 2
    s += polygon([(nx - 20, ny - 8), (nx + 20, ny - 8), (nx + 20, ny + 22), (nx, ny + 44), (nx - 20, ny + 22)], light, 5)
    s += bar(post(3) + post(0) + post(2) + post(1) + beam(3, 2, 1, 0), steel)
    return s


def angelia(p: dict) -> str:
    """A relay mast and two messages leaving it, one a person's and one an agent's, on one line."""
    gold, purple, stone = p["accent"], p["purple"], p["stone"]
    s = plinth(tint(stone, 0.25), shade(stone, 0.12))
    s += prism(0, 10, 70, 26, three(stone), tint(stone, 0.3))
    s += prism(0, 10, 34, 120, three(tint(stone, 0.45)), tint(stone, 0.6), 6, 26)
    s += prism(0, 10, 46, 12, three(gold), gold, 6, 146)
    s += path(f"M0 {n(10 - 158)}v-52") + circle(0, 10 - 218, 10, gold)
    for r in (26, 44):
        s += path(f"M{n(-r)} {n(10 - 218 - r * 0.2)}A{r} {r} 0 0 1 {n(r)} {n(10 - 218 - r * 0.2)}", "none", 5, gold)

    def bubble(x: float, y: float, w: float, h: float, fill: str, tail: int) -> str:
        return (
            path(f"M{n(x + tail * 18)} {n(y)}l{n(tail * -4)} 26 {n(tail * 26)} -26Z", fill, 5)
            + f'<rect x="{n(x - w / 2)}" y="{n(y - h)}" width="{n(w)}" height="{n(h)}" rx="18" fill="{fill}" stroke="{LINE}" stroke-width="5"/>'
        )

    s += bubble(-112, -96, 104, 70, gold, 1)
    s += path(f"M{n(-140)} {n(-144)}h56M{n(-140)} {n(-122)}h36", "none", 7, shade(gold, 0.55))
    s += bubble(118, -40, 96, 64, purple, -1)
    for dx in (-22, 0, 22):
        s += circle(118 + dx, -72, 6, "#FFFFFF", 0)
    return s


def madlab(p: dict) -> str:
    """A calm bench with one flask and one plant, under MADLAB's own mark."""
    indigo, green, bench = p["accent"], p["green"], p["bench"]
    s = plinth(tint(bench, 0.15), shade(bench, 0.15))
    s += prism(-20, 14, 118, 46, three(tint(bench, 0.35)), tint(bench, 0.5))
    # The flask.
    fx, fy = -64, 14 - 50
    s += path(f"M{n(fx - 16)} {n(fy - 112)}h32M{n(fx - 12)} {n(fy - 112)}v40l-34 62q-6 12 8 12h76q14 0 8 -12l-34 -62v-40",
              "#FFFFFF", 6)
    s += path(f"M{n(fx - 32)} {n(fy - 34)}h64l14 24q6 12 -8 12h-76q-14 0 -8 -12Z", indigo, 5)
    for dx, dy, r in ((-8, -52, 6), (10, -70, 4)):
        s += circle(fx + dx, fy + dy, r, tint(indigo, 0.4), 3)
    # The plant.
    px, py = ground(40, 44)
    py -= 46
    s += prism(px, py + 46, 24, 26, three(p["pot"]), tint(p["pot"], 0.2), 5, 46)
    for a in (-2.2, -1.57, -0.94):
        s += path(leaf(px, py - 26, 50, a, 0.3), green, 4)
    s += logo(*ground(138, 20), 78, p["logo"], 104)
    return s



def lifted(x: float, y: float, z: float) -> Point:
    """A point `z` above the plinth's top, from flat coordinates."""
    gx, gy = ground(x, y)
    return (gx, gy - z)


def sheet(x0: float, y0: float, x1: float, y1: float, z: float, fill: str, width: float = 5) -> str:
    """A sheet lying flat, `z` above the ground, between two flat corners."""
    return polygon([lifted(x0, y0, z), lifted(x1, y0, z), lifted(x1, y1, z), lifted(x0, y1, z)], fill, width)


def karafiel(p: dict) -> str:
    """A bastion with a shield on its wall and the stamped papers it keeps: fiscal defence."""
    green, terra, silver, paper = p["accent"], p["terracotta"], p["silver"], "#FFFFFF"
    s = plinth(tint(green, 0.84), shade(green, 0.3))
    x, y = -44, -6
    s += prism(x, y, 106, 18, three(silver), tint(silver, 0.4))
    s += prism(x, y, 88, 112, three(tint(silver, 0.6)), tint(silver, 0.75), 6, 18)
    front = on_face(x, y, 88, 112, 1, 18)

    def f(u: float, v: float) -> str:
        return at(front(u, v))

    s += path(f"M{f(28, 20)}L{f(72, 20)}L{f(72, 48)}Q{f(70, 72)} {f(50, 86)}Q{f(30, 72)} {f(28, 48)}Z", green, 5)
    s += path(f"M{f(40, 48)}L{f(48, 60)}L{f(62, 36)}", "none", 7, paper)
    s += prism(x, y, 100, 16, three(green), tint(green, 0.18), 6, 130)
    corners = hexagon(x, y, 80)
    for i in (4, 5, 3, 0, 2, 1):
        s += prism(corners[i][0], corners[i][1], 17, 22, three(tint(silver, 0.6)), tint(silver, 0.78), 5, 146)
    # Three papers in a pile, the top one stamped.
    for i in range(3):
        s += sheet(34 - i * 4, 40, 106 - i * 4, 104, i * 7, paper)
    for i, length in enumerate((44, 52, 30)):
        a = lifted(40, 54 + i * 14, 14)
        s += path(f"M{at(a)}h{length}", "none", 6, tint(green, 0.45))
    sx, sy = lifted(82, 90, 14)
    s += ellipse(sx, sy, 15, terra, 4)
    s += logo(*ground(130, -34), 78, p["logo"], 104)
    return s


def selva(p: dict) -> str:
    """A desk in a clearing, with one of the agents at work beside it: an office in the jungle."""
    leafy, emerald, wood, pale = p["leaf"], p["accent"], p["wood"], p["pale"]
    s = plinth(p["floor"], p["side"])
    # The jungle behind: two fans of broad leaves.
    for cx, cy, spread in ((-128, -44, (-2.5, -2.05, -1.62, -1.2)), (126, -52, (-1.95, -1.52, -1.1, -0.66))):
        gx, gy = ground(cx, cy)
        for k, a in enumerate(spread):
            s += path(leaf(gx, gy, 150 - 14 * (k % 2), a, 0.3), leafy if k % 2 else tint(leafy, 0.22), 5)
    # The desk and its screen.
    x, y = -30, 24
    s += prism(x, y, 92, 44, three(wood), tint(wood, 0.25))
    sx, sy = x, y - 44
    s += path(f"M{n(sx)} {n(sy)}v-22", "none", 14) + path(f"M{n(sx)} {n(sy)}v-22", "none", 6, pale)
    s += f'<rect x="{n(sx - 66)}" y="{n(sy - 112)}" width="132" height="92" rx="10" fill="{p["screen"]}" stroke="{pale}" stroke-width="6"/>'
    for i, length in enumerate((64, 86, 48)):
        s += path(f"M{n(sx - 46)} {n(sy - 90 + i * 22)}h{length}", "none", 7, emerald if i != 1 else tint(emerald, 0.5))
    # The agent: a body, a head, two eyes and an aerial.
    ax, ay = ground(112, 66)
    s += prism(ax, ay, 32, 40, three(pale), pale, 5)
    s += prism(ax, ay, 38, 36, three(tint(emerald, 0.1)), tint(emerald, 0.4), 5, 46)
    face = on_face(ax, ay, 38, 36, 1, 46)
    for u in (30, 70):
        ex, ey = face(u, 50)
        s += circle(ex, ey, 5.5, p["screen"], 0)
    s += path(f"M{n(ax)} {n(ay - 82)}v-20", "none", 5, pale) + circle(ax, ay - 108, 7, emerald, 4)
    return s


def kalya(p: dict) -> str:
    """An instrument's dial over a row of slots, one of them taken: a scheduling instrument."""
    amber, green, brass, gray, void = p["accent"], p["green"], p["brass"], p["gray"], p["void"]
    s = plinth(p["floor"], gray)
    x, y = 0, -18
    s += prism(x, y, 74, 30, three(shade(brass, 0.25)), shade(brass, 0.1))
    s += prism(x, y, 30, 34, three(brass), tint(brass, 0.2), 5, 30)
    cx, cy, r = x, y - 64 - 96, 100
    s += circle(cx, cy, r, brass, 6) + circle(cx, cy, r - 14, void, 4)
    for k in range(12):
        a = k * math.pi / 6
        inner = r - (40 if k % 3 == 0 else 30)
        s += path(
            f"M{n(cx + inner * math.sin(a))} {n(cy - inner * math.cos(a))}L{n(cx + (r - 24) * math.sin(a))} {n(cy - (r - 24) * math.cos(a))}",
            "none", 6 if k % 3 == 0 else 4, amber if k % 3 == 0 else p["tick"])
    s += path(f"M{n(cx)} {n(cy)}L{n(cx + 40)} {n(cy - 34)}", "none", 8, amber)
    s += path(f"M{n(cx)} {n(cy)}L{n(cx - 12)} {n(cy + 44)}", "none", 5, p["tick"])
    s += circle(cx, cy, 8, amber, 0) + circle(cx + 50, cy + 44, 7, green, 0)
    # The slots along the front: free, taken, free, free, live.
    for i, fill in enumerate((p["slot"], amber, p["slot"], p["slot"], green)):
        gx, gy = ground(-112 + i * 56, 96 - abs(i - 2) * 16)
        s += prism(gx, gy, 24, 12, three(fill), tint(fill, 0.12), 4)
    return s


def forgesight(p: dict) -> str:
    """An anvil with a price tag on its horn, beside bars that step up: what fabrication should cost."""
    blue, emerald, iron, wood = p["accent"], p["emerald"], p["iron"], p["wood"]
    s = plinth(tint(blue, 0.86), shade(blue, 0.35))
    s += logo(*ground(112, -58), 76, p["logo"], 138)
    # The stump and the anvil on it.
    x, y = -34, 14
    s += prism(x, y, 56, 44, three(wood), tint(wood, 0.3))
    b = y - 44
    anvil = [(-44, 0), (44, 0), (44, -10), (26, -22), (22, -44), (64, -52), (64, -74), (-56, -74), (-56, -66),
             (-104, -62), (-104, -56), (-30, -44), (-26, -22), (-44, -10)]
    s += polygon([(x + dx, b + dy) for dx, dy in anvil], iron)
    s += path(f"M{n(x - 52)} {n(b - 66)}h112", "none", 5, tint(iron, 0.35))
    # The tag, tied to the horn.
    tx, ty = x - 94, b - 58
    s += path(f"M{n(tx)} {n(ty)}v20", "none", 4)
    s += polygon([(tx - 20, ty + 34), (tx, ty + 18), (tx + 20, ty + 34), (tx + 20, ty + 74), (tx - 20, ty + 74)], "#FFFFFF", 5)
    s += circle(tx, ty + 36, 4.5, iron, 0) + path(f"M{n(tx - 9)} {n(ty + 56)}h18", "none", 6, emerald)
    # Three bars, each higher than the last.
    for i, (height, fill) in enumerate(((34, tint(blue, 0.5)), (62, tint(blue, 0.22)), (94, blue))):
        gx, gy = ground(58 + i * 44, 104 - i * 34)
        s += prism(gx, gy, 24, height, three(fill), tint(fill, 0.25), 5)
    return s


def cotiza(p: dict) -> str:
    """A made part, the quote for it already written, and the watch that timed it: a quote in a minute."""
    blue, green, purple, paper, steel = p["accent"], p["green"], p["purple"], "#FFFFFF", p["steel"]
    s = plinth(tint(blue, 0.88), shade(blue, 0.3))
    # The part: a hexagonal nut, bored through.
    px, py = ground(-96, 54)
    s += prism(px, py, 62, 34, three(steel), tint(steel, 0.3))
    s += ellipse(px, py - 34, 26, shade(steel, 0.5), 5)
    # The quote: a sheet standing behind it, four lines and their amounts, and the total.
    x, y, w, h = 30, -8, 164, 208
    s += f'<rect x="{n(x - w / 2)}" y="{n(y - h)}" width="{n(w)}" height="{n(h)}" rx="10" fill="{paper}" stroke="{LINE}" stroke-width="6"/>'
    s += path(f"M{n(x - w / 2 + 22)} {n(y - h + 34)}h70", "none", 11, blue)
    for i, length in enumerate((62, 48, 70)):
        ly = y - h + 70 + i * 28
        s += path(f"M{n(x - w / 2 + 22)} {n(ly)}h{length}", "none", 7, p["rule"])
        s += path(f"M{n(x + w / 2 - 46)} {n(ly)}h24", "none", 7, p["rule"])
    ty = y - 34
    s += f'<rect x="{n(x - w / 2 + 18)}" y="{n(ty - 22)}" width="{n(w - 36)}" height="40" rx="10" fill="{green}" stroke="{LINE}" stroke-width="5"/>'
    s += path(f"M{n(x - 12)} {n(ty - 2)}l9 9 16-18", "none", 7, paper)
    # The watch.
    wx, wy = ground(138, 74)
    wy -= 44
    s += path(f"M{n(wx)} {n(wy - 38)}v-14M{n(wx - 10)} {n(wy - 54)}h20", "none", 7)
    s += circle(wx, wy, 38, paper, 6)
    s += path(f"M{n(wx)} {n(wy)}V{n(wy - 26)}A26 26 0 0 1 {n(wx + 26)} {n(wy)}Z", purple, 4)
    return s


def ceq(p: dict) -> str:
    """A control desk, and the same picture come out of it three times: renders you can repeat."""
    green, purple, desk, frame = p["accent"], p["purple"], p["desk"], p["frame"]
    s = plinth(p["floor"], p["side"])
    # Three frames, one behind the other, each with the same picture.
    for i in range(3):
        fx, fy = 36 + i * 36, -46 + i * 30
        s += f'<rect x="{n(fx - 62)}" y="{n(fy - 96)}" width="124" height="96" rx="8" fill="{frame}" stroke="{p["edge"]}" stroke-width="6"/>'
        s += path(f"M{n(fx - 48)} {n(fy - 14)}l30 -44 22 28 14 -16 30 32Z", purple, 0)
        s += circle(fx + 30, fy - 70, 10, green, 0)
    # The desk: three faders and a lit key.
    x, y, h = -66, 58, 46
    s += prism(x, y, 104, h, three(desk), tint(desk, 0.1))
    for i, level in enumerate((0.25, 0.7, 0.45)):
        fx = x - 44 + i * 34
        top, bottom = (fx, y - h - 26), (fx, y - h + 22)
        s += path(f"M{at(top)}L{at(bottom)}", "none", 6, p["edge"])
        ky = top[1] + (bottom[1] - top[1]) * level
        s += path(f"M{n(fx - 11)} {n(ky)}h22", "none", 9, green if i != 1 else purple)
    s += ellipse(x + 62, y - h + 2, 13, green, 4)
    return s


def eido(p: dict) -> str:
    """A camera on its tripod, and the object it looks at rebuilt in points: reality capture."""
    sky, body, floor = p["accent"], p["body"], p["floor"]
    s = plinth(floor, p["side"])
    s += logo(*ground(0, -112), 72, p["logo"], 122, p["steel"])
    # The object: a vase, as the points a scan gives.
    vx, vy = ground(-96, 30)
    for row, radius in enumerate((22, 32, 40, 42, 36, 26, 18, 20, 26)):
        ry = vy - 10 - row * 17
        for k in range(7):
            a = math.pi * (k + 0.5 * (row % 2)) / 7
            s += circle(vx - radius * math.cos(a), ry + radius * 0.22 * math.sin(a), 4.6,
                        tint(sky, 0.1 + 0.5 * abs(math.cos(a))), 0)
    # The tripod and the camera.
    cx, cy = ground(104, 46)
    head = (cx, cy - 118)
    for dx, dy in ((-34, 8), (34, 4), (4, -22)):
        s += path(f"M{at(head)}L{n(cx + dx)} {n(cy + dy)}", "none", 12, p["edge"]) + path(
            f"M{at(head)}L{n(cx + dx)} {n(cy + dy)}", "none", 5, p["steel"])
    s += f'<rect x="{n(cx - 40)}" y="{n(head[1] - 50)}" width="84" height="54" rx="10" fill="{body}" stroke="{p["edge"]}" stroke-width="6"/>'
    s += f'<rect x="{n(cx + 8)}" y="{n(head[1] - 62)}" width="24" height="14" rx="4" fill="{body}" stroke="{p["edge"]}" stroke-width="5"/>'
    lens = (cx - 40, head[1] - 23)
    s += circle(lens[0], lens[1], 21, p["edge"], 0) + circle(lens[0], lens[1], 14, sky, 0)
    # What the camera sees: two rays to the object.
    for target in ((vx + 30, vy - 150), (vx + 34, vy - 16)):
        s += path(f"M{at(lens)}L{at(target)}", "none", 3.5, tint(sky, 0.35), ' stroke-dasharray="3 12"')
    return s


def fashion_cabinet(p: dict) -> str:
    """A dress form with a tape over its shoulder, a pattern piece laid out and a spool of thread."""
    green, linen, gold, paper = p["accent"], p["linen"], p["gold"], "#FFFFFF"
    s = plinth(tint(green, 0.86), shade(green, 0.2))
    # The pattern piece on the table, with its cutting line.
    s += sheet(-128, 26, -34, 100, 0, paper)
    a, b, c = lifted(-116, 88, 0), lifted(-82, 36, 0), lifted(-46, 86, 0)
    s += path(f"M{at(a)}Q{at(b)} {at(c)}", "none", 4, green, ' stroke-dasharray="2 10"')
    # The stand, and the form on it.
    x, y = 26, 6
    s += prism(x, y, 44, 10, three(shade(linen, 0.3)), shade(linen, 0.15), 5)
    s += bar(f"M{n(x)} {n(y - 10)}V{n(y - 84)}", shade(linen, 0.35))
    b0 = y - 78
    s += path(
        f"M{n(x - 42)} {n(b0)}C{n(x - 48)} {n(b0 - 38)} {n(x - 24)} {n(b0 - 56)} {n(x - 28)} {n(b0 - 80)}"
        f"C{n(x - 32)} {n(b0 - 104)} {n(x - 54)} {n(b0 - 112)} {n(x - 52)} {n(b0 - 134)}"
        f"L{n(x - 18)} {n(b0 - 150)}L{n(x - 14)} {n(b0 - 166)}h28L{n(x + 18)} {n(b0 - 150)}L{n(x + 52)} {n(b0 - 134)}"
        f"C{n(x + 54)} {n(b0 - 112)} {n(x + 32)} {n(b0 - 104)} {n(x + 28)} {n(b0 - 80)}"
        f"C{n(x + 24)} {n(b0 - 56)} {n(x + 48)} {n(b0 - 38)} {n(x + 42)} {n(b0)}Z", linen)
    s += path(f"M{n(x)} {n(b0 - 148)}V{n(b0 - 4)}", "none", 3.5, green, ' stroke-dasharray="2 9"')
    s += f'<ellipse cx="{n(x)}" cy="{n(b0 - 166)}" rx="14" ry="5.5" fill="{green}" stroke="{LINE}" stroke-width="5"/>'
    # The tape, over the left shoulder and down.
    tape = (f"M{n(x - 40)} {n(b0 - 20)}C{n(x - 62)} {n(b0 - 70)} {n(x - 50)} {n(b0 - 120)} {n(x - 30)} {n(b0 - 146)}"
            f"C{n(x - 8)} {n(b0 - 162)} {n(x + 26)} {n(b0 - 150)} {n(x + 40)} {n(b0 - 110)}")
    s += path(tape, "none", 15) + path(tape, "none", 8, gold)
    # The spool.
    sx, sy = ground(128, 70)
    s += prism(sx, sy, 28, 6, three(shade(linen, 0.3)), shade(linen, 0.15), 4)
    s += prism(sx, sy, 20, 30, three(green), green, 4, 6)
    s += prism(sx, sy, 28, 6, three(shade(linen, 0.3)), tint(linen, 0.2), 4, 36)
    return s


SCENES: dict[str, Callable[[dict], str]] = {
    "nauta": nauta,
    "tezca": tezca,
    "enclii": enclii,
    "avala": avala,
    "dhanam": dhanam,
    "janua": janua,
    "phynd": phynd,
    "primavera3d": primavera3d,
    "angelia": angelia,
    "madlab": madlab,
    "karafiel": karafiel,
    "selva": selva,
    "kalya": kalya,
    "forgesight": forgesight,
    "cotiza": cotiza,
    "ceq": ceq,
    "eido": eido,
    "fashion-cabinet": fashion_cabinet,
}


def draw(name: str, palette: dict, width: int = 484) -> str:
    """The scene as an SVG element `width` wide, lines rounded as the mark's are."""
    x, y, w, h = VIEW
    return (
        f'<svg class="scene" viewBox="{x} {y} {w} {h}" width="{width}" height="{round(width * h / w)}" '
        f'aria-hidden="true"><g stroke-linejoin="round" stroke-linecap="round">{SCENES[name](palette)}</g></svg>'
    )
