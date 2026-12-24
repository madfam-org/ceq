"""The registry's document of MADFAM's own brand kits, and how it becomes kits.

MADFAM keeps its own brands and its design language in a registry outside ceq
(internal-devops, RFC 0110). That registry is the truth; ceq's kits for tenant
zero are a copy, and ``POST /v1/brand-kits/sync`` is the only thing that writes
them. This module is the part with no database in it:

- the document's shape, CLOSED at every level (a field outside the list is a
  422 for the whole document, so the registry cannot grow a field here by
  accident);
- the refusals a kit can earn (:func:`refusals_for_house`,
  :func:`refusals_for_brand`), each a short code;
- the mapping from the registry's words onto a kit's columns
  (:func:`desired_house`, :func:`desired_brand`).

The document speaks the registry's language (grounds, a brand's four colours, a
face) and the mapping lives here, so that ceq can refuse in the registry's terms
and the sender stays a serializer.

What the mapping puts where
---------------------------
House kit (the design language, one per tenant zero):

==========================  ==================================================
palette ``sky`` … (a ground)  ``{light: day, dark: night}``, one per ground
palette ``onSky`` …           that ground's one text colour, ``{light, dark}``
palette ``brand``             the sky ground
palette ``accent``            the gold ground
palette ``bg`` / ``ink``      the page ground and its text
palette ``line``              the ink of every outline
typography ``heading``        the display face, with its licence
typography ``body``           the text face, with its licence
logos ``mark``                the company's mark, a ``logo-mark`` asset
guidelines                    geometry (squash, line, plinth), parent line,
                              card size, contrast floors, the mark's path
==========================  ==================================================

Brand kit (one per brand of the register):

==========================  ==================================================
palette ``bg``                the register's ``ground``
palette ``ink``               ``ink``
palette ``muted``             ``soft``
palette ``accent``            ``accent``
typography ``heading``        the one face the register holds, its weight, its
                              web-font requests and its licence
logos ``primary``             the brand's mark, a ``logo-primary`` asset, when
                              the register has a file
guidelines                    host, products, the source pin and its notation,
                              why there is no mark, the parent line, the floors
==========================  ==================================================

Left unset on purpose: ``brand``, ``brandStrong``, ``accentSoft``, ``surface``,
``ok``, ``warn`` and ``danger`` (the register holds four colours and names none
of these), ``typography.body`` and ``mono`` for a brand (it holds one face), and
``guidelines.tagline`` and ``voice`` (the words are the messaging house's, and
this document carries none).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal
from xml.etree import ElementTree

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

SCHEMA = "madfam-brand-kits-sync/v1"
#: What ``guidelines.sync.managed_by`` says on a kit this sync wrote. The sync
#: updates and deactivates only kits that carry it.
MANAGED_BY = "madfam-registry-sync"
#: The house kit's key. A brand of the register may not take it.
HOUSE_KEY = "madfam-design-language"
#: The licence id for a stack of the reader's own device fonts: no font file is
#: shipped, fetched or embedded, so there is no licence text to cite. It is
#: still a record somebody wrote; a typeface with no record at all is refused.
DEVICE_STACK = "device-stack"
WORKING_NAME = "(working name)"
MAX_SVG_BYTES = 256 * 1024

# Refusal codes. A refused kit is not written, and one that exists is deactivated.
BRAND_HOLD = "brand_hold"
CLIENT_OWNED = "client_owned"
CLIENT_NAME = "client_name"
LICENCE_EMPTY = "typeface_licence_empty"
MARK_NOT_OURS = "mark_not_ours"

_NOTES = (
    "A copy. The truth is MADFAM's registry (internal-devops, RFC 0110, DL-1); this kit is "
    "written only by the registry sync, and a hand edit is overwritten by the next one."
)

Colour = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]
Line = Annotated[str, StringConstraints(min_length=1, max_length=600, pattern=r"^[^\n\r]+$")]
Key = Annotated[str, StringConstraints(max_length=60, pattern=r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")]
ProductKey = Annotated[str, StringConstraints(max_length=60, pattern=r"^[a-z0-9][a-z0-9_-]*$")]
Host = Annotated[
    str,
    StringConstraints(
        max_length=253,
        pattern=r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$",
    ),
]
Commit = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
RepoPath = Annotated[
    str,
    StringConstraints(
        max_length=300, pattern=r"^[A-Za-z0-9._@()\[\]-]+(/[A-Za-z0-9._@()\[\]-]+)*$"
    ),
]
#: A mark is a file of the registry's own brand folder, and nothing else.
MarkPath = Annotated[
    str,
    StringConstraints(
        max_length=200, pattern=r"^ecosystem/brand/[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*\.svg$"
    ),
]
FontSpec = Annotated[
    str, StringConstraints(max_length=120, pattern=r"^[A-Za-z0-9 ]+(:[a-z,]+@[0-9.,;]+)?$")
]
Weight = Annotated[int, Field(ge=100, le=900)]


class _Closed(BaseModel):
    """Every object of the document refuses a field it does not list."""

    model_config = ConfigDict(extra="forbid")


class Licence(_Closed):
    """A typeface's licence, as somebody read it: which, where, and when."""

    id: Annotated[str, StringConstraints(max_length=80, pattern=r"^[^\n\r]*$")]
    source: (
        Annotated[str, StringConstraints(max_length=300, pattern=r"^https://[^\s]+$")] | None
    ) = None
    read_on: date


class Registry(_Closed):
    """Where and when the document was built, so a kit can say how old it is."""

    repository: Literal["madfam-org/internal-devops"]
    commit: Commit
    brands_last_updated: date
    language_version: Annotated[int, Field(ge=1)]
    language_last_updated: date


class Mark(_Closed):
    path: MarkPath
    sha256: Sha256
    svg: Annotated[str, StringConstraints(min_length=1, max_length=MAX_SVG_BYTES)]

    @model_validator(mode="after")
    def _under_the_brand_folder(self) -> Mark:
        # The pattern lets a dot through, so `..` is refused by name: a path that
        # climbs out is not a file of the registry's brand folder.
        if ".." in self.path.split("/"):
            raise ValueError("a mark's path may not climb out of ecosystem/brand/")
        return self


class Ground(_Closed):
    day: Colour
    night: Colour
    text_day: Colour
    text_night: Colour


class HouseLine(_Closed):
    ink: Colour
    join: Literal["round", "miter", "bevel"]
    cap: Literal["round", "butt", "square"]


class Plinth(_Closed):
    radius: Annotated[int, Field(ge=1, le=10000)]
    depth: Annotated[int, Field(ge=0, le=10000)]


class HouseTypeface(_Closed):
    family: Line
    fallback: Line
    weights: Annotated[list[Weight], Field(min_length=1, max_length=18)]
    licence: Licence | None = None


class HouseTypefaces(_Closed):
    display: HouseTypeface
    text: HouseTypeface


class MadeBy(_Closed):
    es: Line
    en: Line
    pt: Line


class ParentLine(_Closed):
    entity: Line
    made_by: MadeBy


class Card(_Closed):
    width: Annotated[int, Field(ge=1, le=10000)]
    height: Annotated[int, Field(ge=1, le=10000)]


class Floors(_Closed):
    text: Annotated[float, Field(ge=1, le=21)]
    accent: Annotated[float, Field(ge=1, le=21)]


class House(_Closed):
    """The design language: what every product of ours shares."""

    name: Line
    mark: Mark
    squash: Annotated[float, Field(gt=0, le=1)]
    line: HouseLine
    plinth: Plinth
    grounds: Annotated[dict[Key, Ground], Field(min_length=1, max_length=24)]
    typefaces: HouseTypefaces
    parent_line: ParentLine
    card: Card
    floors: Floors

    @model_validator(mode="after")
    def _the_grounds_the_roles_need(self) -> House:
        missing = [name for name in ("sky", "gold", "page") if name not in self.grounds]
        if missing:
            raise ValueError(f"house.grounds lacks {', '.join(missing)}")
        return self


class Product(_Closed):
    key: ProductKey
    name: Line
    client_owned: bool
    brand_hold: bool


class Source(_Closed):
    repository: Annotated[
        str, StringConstraints(max_length=140, pattern=r"^madfam-org/[A-Za-z0-9._-]+$")
    ]
    path: RepoPath
    commit: Commit
    notation: Literal["hex", "converted"]


class Colours(_Closed):
    ground: Colour
    ink: Colour
    soft: Colour
    accent: Colour


class BrandTypeface(_Closed):
    face: Line
    weight: Weight
    google_fonts: Annotated[list[FontSpec], Field(max_length=12)]
    licence: Licence | None = None


class Brand(_Closed):
    key: Key
    name: Annotated[str, StringConstraints(min_length=1, max_length=120, pattern=r"^[^\n\r]+$")]
    host: Host
    products: Annotated[list[Product], Field(min_length=1, max_length=24)]
    source: Source
    colours: Colours
    typeface: BrandTypeface
    mark: Mark | None = None
    mark_why: Line | None = None

    @model_validator(mode="after")
    def _a_mark_or_a_reason(self) -> Brand:
        if (self.mark is None) == (self.mark_why is None):
            raise ValueError(f"brand {self.key}: a mark or why it has none, one of the two")
        return self


class SyncDocument(_Closed):
    """What the registry sends: the house, and every brand of the register."""

    schema_: Literal["madfam-brand-kits-sync/v1"] = Field(alias="schema")
    dry_run: bool = False
    registry: Registry
    house: House
    brands: Annotated[list[Brand], Field(max_length=200)]

    @model_validator(mode="after")
    def _each_brand_once(self) -> SyncDocument:
        house_name = self.house.name.casefold()
        for field, what in (("key", "key"), ("name", "name"), ("host", "host")):
            seen: set[str] = set()
            for brand in self.brands:
                value = str(getattr(brand, field)).casefold()
                if value in seen:
                    raise ValueError(f"two brands share the {what} {getattr(brand, field)!r}")
                seen.add(value)
        for brand in self.brands:
            if brand.key == HOUSE_KEY or brand.name.casefold() == house_name:
                raise ValueError(f"brand {brand.key} takes the house kit's key or name")
        return self


# === A mark that only draws ================================================

_MAY_DRAW = frozenset(
    {
        "svg", "g", "defs", "title", "desc", "path", "rect", "circle", "ellipse", "line",
        "polyline", "polygon", "text", "tspan", "linearGradient", "radialGradient", "stop",
        "clipPath", "mask", "use", "symbol",
    }
)  # fmt: skip
_OUTSIDE = re.compile(r"url\(\s*(?!#)", re.I)


def svg_faults(text: str) -> list[str]:
    """Why a mark's text is not an SVG that only draws. Empty when it is one.

    A logo is fetched by browsers and by renderers, so the file may do nothing
    but draw: no script, no event handler, no embedded picture or page, no
    entity, and no reference to anything outside itself.
    """
    if "<!ENTITY" in text.upper():
        return ["declares an entity"]
    try:
        root = ElementTree.fromstring(text)  # entities are refused above
    except ElementTree.ParseError:
        return ["is not well-formed XML"]
    faults: set[str] = set()
    if root.tag.rpartition("}")[2] != "svg":
        faults.add("its root is not <svg>")
    for node in root.iter():
        tag = node.tag.rpartition("}")[2] if isinstance(node.tag, str) else "?"
        if tag not in _MAY_DRAW:
            faults.add(f"holds <{tag}>, which is not an element that only draws")
        for name, value in node.attrib.items():
            local = name.rpartition("}")[2].lower()
            if local.startswith("on"):
                faults.add(f"<{tag}> has an event handler")
            if local == "href" and not value.startswith("#"):
                faults.add(f"<{tag}> refers outside the file")
            if _OUTSIDE.search(value) or "javascript:" in value.lower():
                faults.add(f"<{tag}> refers outside the file")
    return sorted(faults)


def mark_faults(mark: Mark) -> list[str]:
    """Why a mark is refused: its text is not what its digest says, or it does more than draw."""
    faults = svg_faults(mark.svg)
    if hashlib.sha256(mark.svg.encode("utf-8")).hexdigest() != mark.sha256:
        faults.append("its text is not the file its sha256 names")
    return faults


# === Refusals ==============================================================


def licence_empty(licence: Licence | None) -> bool:
    """Whether nobody has written down this typeface's licence (RFC 0110, DL-7)."""
    if licence is None or not licence.id.strip():
        return True
    return licence.source is None and licence.id != DEVICE_STACK


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")


def refusals_for_house(house: House) -> list[str]:
    reasons: list[str] = []
    if licence_empty(house.typefaces.display.licence) or licence_empty(house.typefaces.text.licence):
        reasons.append(LICENCE_EMPTY)
    if mark_faults(house.mark):
        reasons.append(MARK_NOT_OURS)
    return reasons


def refusals_for_brand(
    brand: Brand, other_tenants: frozenset[str] = frozenset()
) -> list[str]:
    """Why a brand gets no kit. ``other_tenants`` holds every other client's slug and name, slugged.

    The registry's own guard refuses a held name and a client's product before
    a document is built. They are refused again here, because this is the last
    place before a kit exists.
    """
    reasons: list[str] = []
    names = [brand.name, *(product.name for product in brand.products)]
    if any(product.brand_hold for product in brand.products) or any(
        WORKING_NAME in name.casefold() for name in names
    ):
        reasons.append(BRAND_HOLD)
    if any(product.client_owned for product in brand.products):
        reasons.append(CLIENT_OWNED)
    if {brand.key, slug(brand.name)} & other_tenants:
        reasons.append(CLIENT_NAME)
    if licence_empty(brand.typeface.licence):
        reasons.append(LICENCE_EMPTY)
    if brand.mark is not None and mark_faults(brand.mark):
        reasons.append(MARK_NOT_OURS)
    return reasons


# === The mapping ===========================================================


@dataclass(frozen=True)
class DesiredLogo:
    variant: str  # the key in BrandKit.logos
    kind: str  # the BrandAsset kind
    mark: Mark


@dataclass(frozen=True)
class DesiredKit:
    """A kit as the registry says it should be, ready to compare with the stored one."""

    key: str
    kind: Literal["house", "brand"]
    name: str
    description: str
    palette: dict[str, Any]
    typography: dict[str, Any]
    guidelines: dict[str, Any]  # without the `sync` block, which the route writes
    logo: DesiredLogo | None


def _camel(name: str) -> str:
    head, *rest = name.split("-")
    return head + "".join(part.capitalize() for part in rest)


def _licence(licence: Licence | None) -> dict[str, Any] | None:
    if licence is None:
        return None
    return {"id": licence.id, "source": licence.source, "read_on": licence.read_on.isoformat()}


def split_face(face: str) -> tuple[str, str | None]:
    """A CSS face ``'Archivo', sans-serif`` as its first family and the rest."""
    parts = [part.strip().strip("'\"").strip() for part in face.split(",")]
    parts = [part for part in parts if part]
    rest = [part if re.fullmatch(r"[A-Za-z0-9-]+", part) else f"'{part}'" for part in parts[1:]]
    return (parts[0] if parts else face), (", ".join(rest) or None)


def _parent_line(house: House) -> dict[str, Any]:
    return {
        "entity": house.parent_line.entity,
        "made_by": house.parent_line.made_by.model_dump(),
    }


def desired_house(doc: SyncDocument) -> DesiredKit:
    house = doc.house
    palette: dict[str, Any] = {}
    for name, ground in house.grounds.items():
        role = _camel(name)
        palette[role] = {"light": ground.day, "dark": ground.night}
        palette[f"on{role[0].upper()}{role[1:]}"] = {
            "light": ground.text_day,
            "dark": ground.text_night,
        }
    palette["brand"] = palette["sky"]
    palette["accent"] = palette["gold"]
    palette["bg"] = palette["page"]
    palette["ink"] = palette["onPage"]
    palette["line"] = house.line.ink

    def role(face: HouseTypeface) -> dict[str, Any]:
        return {
            "family": face.family,
            "fallback": face.fallback,
            "weights": list(face.weights),
            "licence": _licence(face.licence),
        }

    return DesiredKit(
        key=HOUSE_KEY,
        kind="house",
        name=house.name,
        description=(
            "The part every MADFAM product shares: the mark's geometry, the grounds, the house "
            "typefaces, the parent line and the contrast floors."
        ),
        palette=palette,
        typography={"heading": role(house.typefaces.display), "body": role(house.typefaces.text)},
        guidelines={
            "geometry": {
                "squash": house.squash,
                "line": house.line.model_dump(),
                "plinth": house.plinth.model_dump(),
            },
            "parent_line": _parent_line(house),
            "card": house.card.model_dump(),
            "floors": house.floors.model_dump(),
            "mark": {"path": house.mark.path, "sha256": house.mark.sha256},
            "notes": _NOTES,
        },
        logo=DesiredLogo(variant="mark", kind="logo-mark", mark=house.mark),
    )


def desired_brand(doc: SyncDocument, brand: Brand) -> DesiredKit:
    family, fallback = split_face(brand.typeface.face)
    mark: dict[str, Any]
    if brand.mark is not None:
        mark = {"path": brand.mark.path, "sha256": brand.mark.sha256}
    else:
        mark = {"why": brand.mark_why}
    return DesiredKit(
        key=brand.key,
        kind="brand",
        name=brand.name,
        description=f"{brand.name}, at {brand.host}: its own colours, typeface and mark.",
        palette={
            "bg": brand.colours.ground,
            "ink": brand.colours.ink,
            "muted": brand.colours.soft,
            "accent": brand.colours.accent,
        },
        typography={
            "heading": {
                "family": family,
                "fallback": fallback,
                "weights": [brand.typeface.weight],
                "stack": brand.typeface.face,
                "google_fonts": list(brand.typeface.google_fonts),
                "licence": _licence(brand.typeface.licence),
            }
        },
        guidelines={
            "host": brand.host,
            "products": [{"key": p.key, "name": p.name} for p in brand.products],
            "source": brand.source.model_dump(),
            "mark": mark,
            "parent_line": _parent_line(doc.house),
            "floors": doc.house.floors.model_dump(),
            "notes": _NOTES,
        },
        logo=(
            DesiredLogo(variant="primary", kind="logo-primary", mark=brand.mark)
            if brand.mark is not None
            else None
        ),
    )


def provenance(doc: SyncDocument, content_commit: str) -> dict[str, Any]:
    """The `registry` block of a kit's `guidelines.sync`.

    ``content_commit`` is the registry commit of the document that last CHANGED
    this kit; ``checked_commit`` is the commit of the latest document that found
    it right. A reader takes the kit's age from the first and how recently it
    was confirmed from the second.
    """
    return {
        "repository": doc.registry.repository,
        "content_commit": content_commit,
        "checked_commit": doc.registry.commit,
        "brands_last_updated": doc.registry.brands_last_updated.isoformat(),
        "language_version": doc.registry.language_version,
        "language_last_updated": doc.registry.language_last_updated.isoformat(),
    }
