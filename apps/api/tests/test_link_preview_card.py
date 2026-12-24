"""Tests for the `link-preview-card` template, its typefaces, its marks, its scenes and its render record."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from ceq_api.render import svgmark, typeset
from ceq_api.render.records import RenderRecords, canonical
from ceq_api.render.renderers import link_preview_card as template
from ceq_api.render.renderers import registry
from ceq_api.render.renderers.link_preview_card import LinkPreviewCardRenderer
from ceq_api.render.vendor import preview_card_scenes as scenes

RENDER = Path(template.__file__).resolve().parent.parent
FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "link_preview_cards.json").read_text(encoding="utf-8")
)


def _expand(card: dict[str, Any]) -> dict[str, Any]:
    """A fixture card with each `@name` replaced by the mark it names."""
    card = copy.deepcopy(card)
    for holder in (card, card.get("parent") or {}):
        mark = holder.get("mark_svg")
        if isinstance(mark, str) and mark.startswith("@"):
            holder["mark_svg"] = FIXTURE["marks"][mark[1:]]
    return card


CARDS = {slug: _expand(card) for slug, card in FIXTURE["cards"].items()}
RENDERER = LinkPreviewCardRenderer()


def card(slug: str = "nauta", **changes: Any) -> dict[str, Any]:
    data = copy.deepcopy(CARDS[slug])
    for key, value in changes.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    return data


# ---------- the template ----------


def test_the_template_is_registered_with_a_version() -> None:
    renderer = registry.get("link-preview-card")
    assert (renderer.template, renderer.content_type, renderer.extension) == (
        "link-preview-card",
        "image/png",
        "png",
    )
    assert renderer.version == FIXTURE["template_version"], (
        "the template's version moved: render the fixture again and record the new checksums with it"
    )


def test_a_card_is_a_png_of_1200_by_630() -> None:
    png = RENDERER.render(card())
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and png[12:16] == b"IHDR"
    assert (int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")) == (1200, 630)


def test_the_same_data_gives_the_same_bytes_on_two_runs() -> None:
    for slug in ("nauta", "madfam", "karafiel"):
        assert RENDERER.render(card(slug)) == RENDERER.render(card(slug))
    fresh = LinkPreviewCardRenderer()
    assert fresh.render(card()) == RENDERER.render(card())


@pytest.mark.parametrize("slug", sorted(CARDS))
def test_each_card_is_the_bytes_on_record(slug: str) -> None:
    """The proof of determinism across machines: these checksums were recorded on one machine (macOS) and must be
    reproduced on every other, CI's Linux included. They are also the bump-version gate: a change that moves a
    pixel fails here until the template's version is bumped and the checksums are recorded again."""
    assert hashlib.sha256(RENDERER.render(CARDS[slug])).hexdigest() == FIXTURE["sha256"][slug], (
        f"{slug}: the template gives other bytes than version {FIXTURE['template_version']} is on record for. "
        "If a pixel was meant to move, bump LinkPreviewCardRenderer.version and record the fixture again."
    )


def test_the_fixture_holds_every_scene_this_template_draws() -> None:
    drawn = {data["scene"]["name"] for data in CARDS.values() if "scene" in data}
    assert drawn == set(scenes.SCENES)


# ---------- the layout the owner chose ----------


@pytest.mark.parametrize(
    ("slug", "rows"),
    [
        ("janua-docs", ["Complete documentation", "for the Janua", "identity platform."]),
        ("madlab", ["Project", "management for", "neurodivergent minds."]),
        ("nauta", ["Tu operación en un solo", "acceso, con dirección", "tecnológica a bordo."]),
        ("janua", ["Self-hosted", "identity platform."]),
        ("eido", ["Capture reality.", "Command form."]),
    ],
)
def test_a_line_is_broken_into_the_rows_of_the_card_the_owner_chose(
    slug: str, rows: list[str]
) -> None:
    line = CARDS[slug]["line"]
    size = template.line_size(line)
    setter = typeset.Setter(
        typeset.resolve(template.SHARED_FACE, 600, size),
        size,
        CARDS[slug]["lang"],
        template.LINE_SPACING * size,
    )
    assert template.balanced(line, setter, template.LINE_COLUMN) == rows


def test_sizes_follow_the_length_of_the_line_and_of_the_name() -> None:
    assert [template.line_size("x" * n) for n in (24, 25, 36, 37, 50, 51, 58, 59)] == [
        88,
        76,
        76,
        64,
        64,
        56,
        56,
        50,
    ]
    assert [template.name_size("x" * n) for n in (9, 10, 13, 14)] == [84, 72, 72, 60]


def test_a_baseline_falls_on_a_whole_pixel_as_the_browser_draws_it() -> None:
    # Figtree at 50 px: an ascent of exactly 47.5 px, which the browser takes as 47. The row sits at 107, not 108.
    setter = typeset.Setter(typeset.resolve(template.SHARED_FACE, 600, 50), 50)
    assert setter.rounded == (47, 13)
    assert template._baseline(64, 53, setter) == 107.0


def test_the_card_is_one_svg_with_no_live_text_and_no_outside_reference() -> None:
    for slug in ("karafiel", "madlab", "madfam", "avala"):
        svg = RENDERER.svg(card(slug))
        assert (
            "<text" not in svg
            and "<image" not in svg
            and "http" not in svg.replace('xmlns="http://www.w3.org/2000/svg"', "")
        )


# ---------- refusals ----------


def refused(data: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        RENDERER.render(data)


def test_a_line_that_carries_a_number_is_refused() -> None:
    refused(card(line="Used by 24 teams."), "carries a number")
    refused(card(line="From $9 a month."), "carries a number")


def test_a_line_may_name_a_thing_with_a_digit_in_it() -> None:
    assert RENDERER.render(card(line="Advanced 3D modeling."))[:4] == b"\x89PNG"


def test_a_line_too_long_to_fit_is_refused() -> None:
    refused(card(line="palabra " * 9), "more than 68")
    # Within the length, but more rows than a card has room for: refused before its breaks are weighed.
    refused(
        card(line="Wwwwwwwwwwwwww mmmmmmmmmmmmmm Wwwwwwwwwwwwww mmmmmmmmmmmmmm wwwwwwww"),
        "does not fit its column",
    )


def test_a_mark_that_is_not_svg_is_refused() -> None:
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64).decode()
    for mark, why in (
        (png, "does not parse as XML"),
        (f"data:image/png;base64,{png}", "does not parse as XML"),
        ("<html><body>mark</body></html>", "root element is <html>"),
        ("", "it is empty"),
    ):
        refused(card("avala", mark_svg=mark), why)
    parent = {**CARDS["nauta"]["parent"], "mark_svg": "not a drawing"}
    refused(card(parent=parent), "does not parse as XML")


@pytest.mark.parametrize(
    ("inner", "why"),
    [
        ("<script>alert(1)</script>", "<script>"),
        ('<image href="https://example.com/a.png" width="1" height="1"/>', "<image>"),
        (
            "<foreignObject><p xmlns='http://www.w3.org/1999/xhtml'>x</p></foreignObject>",
            "<foreignObject>",
        ),
        ('<rect width="1" height="1" onclick="alert(1)"/>', "script"),
        (
            '<rect width="1" height="1" fill="url(https://example.com/p.svg#g)"/>',
            "points outside itself",
        ),
        ('<g><path d="M0 0"/><a href="https://example.com"><path d="M0 0"/></a></g>', "<a>"),
        ("<style>@import url(https://example.com/x.css);</style>", "<style>"),
    ],
)
def test_a_mark_that_is_not_a_self_contained_drawing_is_refused(inner: str, why: str) -> None:
    mark = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">{inner}</svg>'
    refused(card("avala", mark_svg=mark), why)


def test_a_mark_that_declares_an_entity_is_refused() -> None:
    mark = '<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1">&x;</svg>'
    refused(card("avala", mark_svg=mark), "declares an entity")


def test_a_scene_the_template_does_not_know_is_refused() -> None:
    refused(card(scene={"name": "castle", "colours": {}}), "names no scene this template knows")


def test_a_scene_colour_that_is_missing_or_not_the_scenes_is_refused() -> None:
    refused(
        card(scene={"name": "nauta", "colours": {"sea": "#0A2A66"}}), r"colours.*gold is required"
    )
    refused(
        card(
            scene={
                "name": "nauta",
                "colours": {"sea": "#0A2A66", "gold": "#C79A3E", "sky": "#FFFFFF"},
            }
        ),
        "outside the closed list",
    )
    refused(
        card(scene={"name": "nauta", "colours": {"sea": "navy", "gold": "#C79A3E"}}),
        "six-digit hex",
    )


def test_colours_under_the_contrast_floors_are_refused() -> None:
    base = CARDS["nauta"]["colours"]
    refused(
        card(colours={**base, "ink": "#8A94A6"}),
        r"ink on the ground is \d\.\d\d:1, under the floor of 4.5:1",
    )
    refused(
        card(colours={**base, "soft": "#9AA5B8"}),
        r"soft on the ground is \d\.\d\d:1, under the floor of 4.5:1",
    )
    refused(
        card(colours={**base, "accent": "#A9C4F0"}),
        r"accent on the ground is \d\.\d\d:1, under the floor of 3.0:1",
    )


def test_the_floors_are_the_design_languages() -> None:
    assert (template.FLOOR_TEXT, template.FLOOR_ACCENT) == (4.5, 3.0)
    assert round(template.contrast("#000000", "#FFFFFF"), 1) == 21.0
    # An accent may sit between the two floors: 3:1 is enough for the name, not for text.
    base = CARDS["nauta"]["colours"]
    passing = {**base, "accent": "#5B84D8"}
    assert 3.0 <= template.contrast(passing["accent"], passing["ground"]) < 4.5
    assert RENDERER.render(card(colours=passing))[:4] == b"\x89PNG"


@pytest.mark.parametrize(
    "change",
    [
        {"tagline": "More than a card."},
        {"price": "9"},
        {"line_source": "somewhere"},
        {"google_fonts": ["Inter"]},
        {"colours": {**CARDS["nauta"]["colours"], "glow": "#FFFFFF"}},
        {
            "typeface": {
                "face": "'Archivo', sans-serif",
                "weight": 800,
                "url": "https://example.com/font.woff2",
            }
        },
        {"scene": {**CARDS["nauta"]["scene"], "logo": "x.svg"}},
        {"parent": {**CARDS["nauta"]["parent"], "href": "https://example.com"}},
    ],
)
def test_data_outside_the_closed_list_of_fields_is_refused(change: dict[str, Any]) -> None:
    refused(card(**change), "outside the closed list of fields")


def test_the_closed_list_is_what_the_manifest_and_the_register_give() -> None:
    assert {
        "name",
        "host",
        "lang",
        "line",
        "colours",
        "typeface",
        "scene",
        "mark_svg",
        "parent",
        "entity",
    } == template.FIELDS
    for data in CARDS.values():
        assert set(data) <= template.FIELDS


def test_a_required_field_is_required() -> None:
    for key in ("name", "host", "lang", "line", "colours", "typeface"):
        refused(card(**{key: None}), f"card.{key} is required")


def test_a_product_card_and_the_company_card_are_two_closed_shapes() -> None:
    refused(card(parent=None), "card.parent must be an object")
    refused(card(entity={"name": "X", "place": "Y"}), "card.entity is the company's own card's")
    refused(card("madfam", entity=None), "card.entity must be an object")
    refused(card("madfam", parent=CARDS["nauta"]["parent"]), "card.parent is a product's card's")
    refused(card("madfam", mark_svg=None), "a card carries a scene, or the company's own mark")
    refused(card("avala", mark_svg=None), "holds the product's mark")
    refused(card("nauta", mark_svg=FIXTURE["marks"]["avala"]), "has no place for a mark")


def test_a_typeface_that_is_not_bundled_is_refused_and_says_what_is() -> None:
    refused(card(typeface={"face": "'Comic Neue'", "weight": 700}), "no typeface of .* is bundled")
    refused(
        card(typeface={"face": "'Archivo', sans-serif", "weight": 50}), "weight from 100 to 900"
    )


def test_a_host_and_a_language_are_checked() -> None:
    refused(card(host="https://nauta.quest/"), "not a host name")
    refused(card(lang="Spanish"), "not a language tag")


# ---------- typefaces ----------


def test_every_bundled_typeface_is_the_file_on_record_with_its_licence() -> None:
    fonts = RENDER / "assets" / "fonts"
    manifest = json.loads((fonts / "FONTS.json").read_text(encoding="utf-8"))["fonts"]
    listed = {row["file"]: row for row in manifest}
    assert {path.name for path in fonts.glob("*.ttf")} == set(listed)
    for name, row in listed.items():
        assert hashlib.sha256((fonts / name).read_bytes()).hexdigest() == row["sha256"], name
        licence = fonts / row["licence_file"]
        assert licence.is_file() and licence.stat().st_size > 1000, name
        # A typeface enters only once its licence was read: where, and on which day.
        assert (
            row["licence"] and row["licence_url"].startswith("https://") and row["licence_read"]
        ), name
        assert row["source"].startswith("https://") and len(row["source_sha256"]) == 64, name


def test_every_file_the_typeface_table_names_is_bundled() -> None:
    fonts = RENDER / "assets" / "fonts"
    for family, weights in typeset.FAMILIES.items():
        for file in weights.values():
            sizes = typeset.OPTICAL.get(family, (0,))
            for size in sizes:
                assert (fonts / file.format(size=size)).is_file(), (family, file)


def test_a_font_family_list_resolves_to_its_first_bundled_name() -> None:
    assert typeset.family_names("'Inter Tight', Inter, system-ui, sans-serif") == [
        "inter tight",
        "inter",
        "system-ui",
        "sans-serif",
    ]
    assert typeset.resolve("'Inter', system-ui, sans-serif", 700, 84).file == "Inter-700.ttf"
    madlab = typeset.resolve("-apple-system, 'Segoe UI', Roboto, sans-serif", 300, 84)
    assert (madlab.family, madlab.file, madlab.substituted) == ("roboto", "Roboto-300.ttf", True)
    enclii = typeset.resolve("ui-monospace, 'SF Mono', Menlo, monospace", 700, 84)
    assert (enclii.family, enclii.file, enclii.substituted) == (
        "monospace",
        "DejaVuSansMono-Bold.ttf",
        True,
    )
    assert typeset.resolve("'Fraunces', serif", 600, 84).file == "Fraunces-600-opsz84.ttf"
    assert typeset.resolve("'Fraunces', serif", 600, 60).file == "Fraunces-600-opsz60.ttf"
    assert not typeset.resolve("'Archivo', sans-serif", 800, 84).substituted


def test_a_weight_is_matched_as_a_browser_matches_it() -> None:
    # Georgia has a regular and a bold; a weight of 500 takes the regular, as it did on the chosen card.
    georgia = typeset.resolve("Georgia, 'Iowan Old Style', Cambria, serif", 500, 60)
    assert (georgia.family, georgia.weight, georgia.file) == ("serif", 400, "Gelasio-400.ttf")
    assert typeset.nearest_weight(500, [400, 700]) == 400
    assert typeset.nearest_weight(450, [400, 500, 700]) == 500
    assert typeset.nearest_weight(300, [400, 700]) == 400
    assert typeset.nearest_weight(600, [400, 700]) == 700
    assert typeset.nearest_weight(900, [400, 700]) == 700


def test_text_the_typeface_has_no_glyph_for_is_refused() -> None:
    setter = typeset.Setter(typeset.resolve("'Amarante', serif", 400, 84), 84)
    with pytest.raises(typeset.TypefaceError, match="no glyph for"):
        setter.outline("名前", 0, 0)
    refused(card("madfam", name="名前"), "no glyph for")


def test_spaced_letters_carry_no_ligature() -> None:
    plain = typeset.Setter(typeset.resolve(template.SHARED_FACE, 600, 64), 64)
    spaced = typeset.Setter(
        typeset.resolve(template.SHARED_FACE, 600, 64), 64, letter_spacing=-1.92
    )
    assert spaced.width("fiscal") == pytest.approx(
        sum(spaced.width(letter) for letter in "fiscal"), abs=6.0
    )
    assert plain.width("ab") - spaced.width("ab") == pytest.approx(2 * 1.92)


# ---------- marks ----------


def test_a_mark_is_embedded_with_its_ids_prefixed() -> None:
    embedded = svgmark.embed(FIXTURE["marks"]["avala"], 10, 20, 82, 82, "product-")
    assert embedded.startswith('<svg x="10" y="20" width="82" height="82" viewBox="0 0 64 64"')
    assert (
        'id="product-avala"' in embedded
        and "url(#product-avala)" in embedded
        and "url(#avala)" not in embedded
    )


def test_live_text_in_a_mark_becomes_outlines() -> None:
    embedded = svgmark.embed(FIXTURE["marks"]["karafiel"], 0, 0, 78, 78, "product-", "es")
    assert "<text" not in embedded and '<path d="M' in embedded and 'fill="#ffffff"' in embedded


def test_an_attribute_of_another_vocabulary_is_not_written_into_the_drawing() -> None:
    mark = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:ed="https://example.com/editor" viewBox="0 0 10 10">'
        '<rect width="10" height="10" fill="#112233" ed:fill="url(https://example.com/paint.svg#p)" ed:label="x"/>'
        "</svg>"
    )
    embedded = svgmark.embed(mark, 0, 0, 10, 10, "m-")
    assert (
        embedded.count("fill=") == 1 and "example.com" not in embedded and "label" not in embedded
    )


def test_a_mark_without_a_view_box_is_stretched_to_its_box_as_a_browser_does() -> None:
    embedded = svgmark.embed(FIXTURE["marks"]["madfam"], 744, 84, 372, 372, "mark-")
    assert 'viewBox="0 0 934 942" preserveAspectRatio="none"' in embedded
    assert svgmark.size(FIXTURE["marks"]["madfam"]) == (934.0, 942.0)


# ---------- scenes ----------


def test_the_scenes_are_the_file_internal_devops_draws_with() -> None:
    vendored = json.loads((RENDER / "vendor" / "VENDORED.json").read_text(encoding="utf-8"))[
        "files"
    ][0]
    copy_ = (RENDER / "vendor" / vendored["file"]).read_bytes()
    assert hashlib.sha256(copy_).hexdigest() == vendored["sha256"], (
        "render/vendor/preview_card_scenes.py is not the file VENDORED.json records. It is a byte-for-byte copy of "
        "internal-devops scripts/preview_card_scenes.py: never edit it here. To take a change, copy the file, set "
        "the checksum, bump the template's version, and set the same checksum in internal-devops "
        "ecosystem/brand/ceq-card-template.json."
    )
    assert (vendored["repository"], vendored["path"]) == (
        "madfam-org/internal-devops",
        "scripts/preview_card_scenes.py",
    )


def test_each_scenes_own_colours_are_learnt_from_its_drawing() -> None:
    assert set(template.SCENE_KEYS) == set(scenes.SCENES)
    assert template.SCENE_KEYS["nauta"] - template._CARD_KEYS == {"sea", "gold"}
    with_mark = {name for name, keys in template.SCENE_KEYS.items() if "logo" in keys}
    assert with_mark == {"avala", "madlab", "karafiel", "forgesight", "eido"}


# ---------- the record ----------


class FakeBucket:
    """An in-memory stand-in for the R2 client's five calls the render path makes."""

    is_configured = True

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.puts: list[str] = []

    def storage_uri_for(self, key: str) -> str:
        return f"r2://ceq-assets/{key}"

    def get_public_url(self, uri: str) -> str:
        return f"https://cdn.ceq.lol/{uri.split('/', 3)[-1]}"

    async def head_object(self, key: str) -> bool:
        return key in self.objects

    async def get_object(self, key: str) -> bytes | None:
        return self.objects.get(key)

    async def put_object(
        self, key: str, body: bytes, content_type: str = "", cache_control: str | None = None
    ) -> str:
        self.objects[key] = body
        self.puts.append(key)
        return self.storage_uri_for(key)

    async def list_keys(self, prefix: str, limit: int = 5000) -> list[str]:
        return sorted(key for key in self.objects if key.startswith(prefix))[:limit]


@pytest.fixture
def bucket(app) -> FakeBucket:
    from ceq_api.storage import get_storage

    fake = FakeBucket()

    async def override() -> FakeBucket:
        return fake

    app.dependency_overrides[get_storage] = override
    return fake


def ask(client, slug: str = "nauta", **changes: Any):
    body = {
        "subject": slug,
        "data": card(slug),
        "source": "madfam-org/internal-devops@abc ecosystem/brand/preview-cards.yaml",
    }
    body.update(changes)
    return client.post("/v1/render/link-preview-card", json=body)


def test_a_card_is_rendered_stored_and_put_on_record(client, bucket, mock_user) -> None:
    response = ask(client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["template"], body["template_version"], body["cached"]) == (
        "link-preview-card",
        RENDERER.version,
        False,
    )
    picture = bucket.objects[f"render/link-preview-card/{body['hash']}.png"]
    assert (
        hashlib.sha256(picture).hexdigest()
        == FIXTURE["sha256"]["nauta"]
        == body["record"]["object_sha256"]
    )
    assert body["record"]["object_bytes"] == len(picture)

    tenant = str(mock_user.org_id)
    assert body["record"]["tenant"] == tenant
    record = json.loads(
        bucket.objects[f"render-records/{tenant}/link-preview-card/nauta/{body['hash']}.json"]
    )
    # What was rendered, from which data, by which template version, when, by whom, and where the object is.
    assert record["data"] == card()
    assert (
        record["data_sha256"]
        == hashlib.sha256(canonical(card())).hexdigest()
        == body["record"]["data_sha256"]
    )
    assert (record["template"], record["template_version"], record["hash"]) == (
        "link-preview-card",
        RENDERER.version,
        body["hash"],
    )
    assert record["object"] == {
        "storage_uri": body["storage_uri"],
        "content_type": "image/png",
        "sha256": FIXTURE["sha256"]["nauta"],
        "bytes": len(picture),
    }
    assert record["rendered_at"] and record["rendered_by"] == f"user:{mock_user.id}"
    assert record["source"].startswith("madfam-org/internal-devops@")
    faces = {row["role"]: row for row in record["made_with"]["typefaces"]}
    assert (faces["name"]["family"], faces["name"]["file"], faces["name"]["substituted"]) == (
        "archivo",
        "Archivo-800.ttf",
        False,
    )
    pointer = json.loads(
        bucket.objects[f"render-records/{tenant}/link-preview-card/nauta/current.json"]
    )
    assert pointer["hash"] == body["hash"] and pointer["replaced"] is None


def test_the_same_request_returns_the_same_object_and_the_same_record(client, bucket) -> None:
    first = ask(client).json()
    written = list(bucket.puts)
    second = ask(client)
    assert second.status_code == 200
    assert second.json()["cached"] is True
    assert second.json()["record"] == first["record"] and second.json()["hash"] == first["hash"]
    assert bucket.puts == written, "a repeated request wrote again; a record is written once"


def test_a_render_cached_without_a_record_gets_its_record(client, bucket) -> None:
    plain = client.post(
        "/v1/render/thumbnail", json={"template": "link-preview-card", "data": card()}
    )
    assert plain.status_code == 200 and not any(
        key.startswith("render-records/") for key in bucket.objects
    )
    recorded = ask(client)
    assert recorded.status_code == 200 and recorded.json()["cached"] is True
    assert recorded.json()["record"]["object_sha256"] == FIXTURE["sha256"]["nauta"]


def test_the_list_says_which_render_is_current_and_keeps_the_earlier_ones(
    client, bucket, monkeypatch
) -> None:
    first = ask(client).json()
    ask(client, "avala")
    changed = card(line="Tu operación en un solo acceso.")
    second = client.post(
        "/v1/render/link-preview-card", json={"subject": "nauta", "data": changed}
    ).json()
    assert second["hash"] != first["hash"]

    listed = client.get("/v1/render/link-preview-cards")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert (body["template"], body["template_version"]) == ("link-preview-card", RENDERER.version)
    rows = {row["subject"]: row for row in body["subjects"]}
    assert set(rows) == {"avala", "nauta"}
    assert rows["nauta"]["hash"] == second["hash"] and rows["nauta"]["superseded"] == [
        first["hash"]
    ]
    assert rows["nauta"]["up_to_date"] is True and rows["nauta"]["url"] == second["url"]
    assert rows["avala"]["superseded"] == []

    # A template bumped after a render leaves the record in place and says the picture is no longer up to date.
    monkeypatch.setattr(registry.get("link-preview-card"), "version", "2", raising=False)
    stale = {
        row["subject"]: row
        for row in client.get("/v1/render/link-preview-cards").json()["subjects"]
    }
    assert (
        stale["nauta"]["up_to_date"] is False
        and stale["nauta"]["template_version"] == RENDERER.version
    )


def test_going_back_to_an_earlier_render_makes_it_current_again(client, bucket) -> None:
    first = ask(client).json()
    client.post(
        "/v1/render/link-preview-card", json={"subject": "nauta", "data": card(line="Otra línea.")}
    )
    again = ask(client).json()
    assert (
        again["hash"] == first["hash"]
        and again["record"]["rendered_at"] == first["record"]["rendered_at"]
    )
    row = client.get("/v1/render/link-preview-cards").json()["subjects"][0]
    assert row["hash"] == first["hash"] and len(row["superseded"]) == 1


def test_a_tenant_sees_only_its_own_cards(client, bucket, mock_user) -> None:
    ask(client)
    other = "11111111-2222-3333-4444-555555555555"
    stranger = f"render-records/{other}/link-preview-card/tezca/"
    bucket.objects[stranger + "current.json"] = canonical(
        {"hash": "f" * 64, "template_version": "1"}
    )
    bucket.objects[stranger + "f" * 64 + ".json"] = b"{}"
    subjects = [
        row["subject"] for row in client.get("/v1/render/link-preview-cards").json()["subjects"]
    ]
    assert subjects == ["nauta"]


def test_a_refused_card_answers_422_and_leaves_no_record(client, bucket) -> None:
    for data, why in (
        (card(line="Used by 24 teams."), "carries a number"),
        (card("avala", mark_svg="not a drawing"), "is not SVG"),
        (card(scene={"name": "castle"}), "names no scene"),
        (card(colours={**CARDS["nauta"]["colours"], "ink": "#8A94A6"}), "under the floor"),
        (card(tagline="x"), "outside the closed list"),
    ):
        response = client.post(
            "/v1/render/link-preview-card", json={"subject": "nauta", "data": data}
        )
        assert response.status_code == 422, response.text
        assert why in response.json()["detail"]
    assert bucket.objects == {}


def test_a_subject_is_a_slug(client, bucket) -> None:
    for subject in ("Nauta", "../other-tenant", "a/b", ""):
        assert ask(client, subject=subject).status_code == 422, subject
    assert bucket.objects == {}


def test_without_storage_nothing_is_rendered_or_listed(client, bucket) -> None:
    bucket.is_configured = False
    assert ask(client).status_code == 503
    assert client.get("/v1/render/link-preview-cards").status_code == 503


def test_a_record_that_cannot_be_written_is_an_error_not_a_silent_render(client, bucket) -> None:
    put = bucket.put_object

    async def failing(key: str, body: bytes, **kwargs: Any) -> str:
        if key.startswith("render-records/"):
            raise RuntimeError("R2 is down")
        return await put(key, body, **kwargs)

    bucket.put_object = failing  # type: ignore[method-assign]
    response = ask(client)
    assert response.status_code == 500 and "record write" in response.json()["detail"]


@pytest.mark.asyncio
async def test_a_record_is_written_once() -> None:
    bucket = FakeBucket()
    records = RenderRecords(bucket)  # type: ignore[arg-type]
    args = {
        "tenant": "t",
        "template": "link-preview-card",
        "template_version": "1",
        "subject": "nauta",
        "digest": "a" * 64,
        "data": {"k": "v"},
        "storage_uri": "r2://b/k",
        "content_type": "image/png",
        "rendered_by": "service:x",
    }
    first = await records.write(rendered=b"one", **args)
    second = await records.write(rendered=b"two", **args)
    assert second == first and first["object"]["sha256"] == hashlib.sha256(b"one").hexdigest()
    with pytest.raises(ValueError, match="slug"):
        records.record_key("t", "link-preview-card", "../x", "a" * 64)


# ---------- storage ----------


class _Boto:
    def __init__(self) -> None:
        self.pages = [
            {
                "Contents": [{"Key": "p/a"}, {"Key": "p/b"}],
                "IsTruncated": True,
                "NextContinuationToken": "t",
            },
            {"Contents": [{"Key": "p/c"}], "IsTruncated": False},
        ]
        self.calls: list[dict[str, Any]] = []

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.pages[1 if kwargs.get("ContinuationToken") else 0]

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803 - boto3's own argument names
        if Key == "missing":
            error = RuntimeError("no such key")
            error.response = {"Error": {"Code": "NoSuchKey"}}  # type: ignore[attr-defined]
            raise error
        if Key == "broken":
            raise RuntimeError("the bucket is unreachable")

        class Body:
            @staticmethod
            def read() -> bytes:
                return b"bytes"

        return {"Body": Body()}


@pytest.mark.asyncio
async def test_storage_reads_an_object_and_lists_a_prefix() -> None:
    from ceq_api.storage import StorageClient

    storage = StorageClient()
    storage._client = _Boto()
    assert await storage.get_object("there") == b"bytes"
    assert await storage.get_object("missing") is None
    with pytest.raises(RuntimeError, match="unreachable"):
        await storage.get_object("broken")
    assert await storage.list_keys("p/") == ["p/a", "p/b", "p/c"]
    assert storage._client.calls[1]["ContinuationToken"] == "t"
    assert await storage.list_keys("p/", limit=2) == ["p/a", "p/b"]
