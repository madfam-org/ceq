#!/usr/bin/env python3
"""Make the typefaces the `link-preview-card` template sets its type with.

WHY THIS EXISTS
===============
The template (apps/api/src/ceq_api/render/renderers/link_preview_card.py) draws text as outlines and fetches
nothing while it renders. Its output must be the same bytes on every machine. A variable font is interpolated in
floating point when it is drawn, and two builds of the same library may round the last bit differently, so the
template is given STATIC fonts instead: each one is the official variable font pinned at the one weight (and, where
the font has them, the one width and optical size) a card uses. A static font's outlines and advances are whole
numbers, so there is nothing left to round.

WHAT IT DOES
============
For each row of FONTS it downloads the official file at a pinned commit, checks its SHA-256, pins its axes with
fontTools (a font that is already static is copied byte for byte), and writes the result and its licence into
apps/api/src/ceq_api/render/assets/fonts/. It then writes FONTS.json there: for every bundled file, where it came
from, what was done to it, the licence, where the licence was read and on which day, and the SHA-256 of the result.
tests/test_link_preview_card.py checks every bundled file against FONTS.json, so a file cannot be swapped silently.

A TYPEFACE ENTERS ONLY ONCE ITS LICENCE HAS BEEN READ (RFC 0110, DL-7). `licence_read` is the day a person or an
agent read the licence text at `licence_url`. Add no row whose licence you have not read.

Every instanced font is a «Modified Version» under the SIL Open Font License 1.1, which permits it; none of the
instanced families declares a Reserved Font Name. Amarante declares one and is bundled unmodified.

Usage (needs the network and fontTools; the API itself needs neither):
  pip install 'fonttools==4.69.1'
  python3 scripts/vendor-link-preview-fonts.py            # write the fonts, the licences and FONTS.json
  python3 scripts/vendor-link-preview-fonts.py --check    # make nothing; compare what is bundled with FONTS.json
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import tarfile
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "apps" / "api" / "src" / "ceq_api" / "render" / "assets" / "fonts"

GOOGLE_FONTS_COMMIT = "ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9"
GOOGLE_FONTS = f"https://raw.githubusercontent.com/google/fonts/{GOOGLE_FONTS_COMMIT}/ofl"
GOOGLE_FONTS_PAGE = f"https://github.com/google/fonts/blob/{GOOGLE_FONTS_COMMIT}/ofl"
DEJAVU_ARCHIVE = "https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/dejavu-fonts-ttf-2.37.tar.bz2"
DEJAVU_LICENCE = "https://raw.githubusercontent.com/dejavu-fonts/dejavu-fonts/version_2_37/LICENSE"
OFL = "SIL Open Font License 1.1"
LICENCE_READ = "2026-12-24"

#: family directory in google/fonts, source file, its SHA-256, and the instances to make: (output name, axes).
#: An empty axes dict means the file is static already and is copied unchanged.
FONTS: list[dict] = [
    {
        "dir": "figtree",
        "file": "Figtree[wght].ttf",
        "sha256": "26ad3db9b31ff7dde67a91ff515d022d2f495cd506590699cf264f0bfe6fb714",
        "instances": [("Figtree-500.ttf", {"wght": 500}), ("Figtree-600.ttf", {"wght": 600})],
    },
    {
        "dir": "amarante",
        "file": "Amarante-Regular.ttf",
        "sha256": "de5eb7cc2b13632fe3f9fedbe4dc34571a76758cfb52b71fdace8fc4a7638a2f",
        "instances": [("Amarante-Regular.ttf", {})],
    },
    {
        "dir": "archivo",
        "file": "Archivo[wdth,wght].ttf",
        "sha256": "0e094a7d3c7c4c25cf1310c4b30014f1dae9332220b1c2c88f4fa996f0b05053",
        "instances": [("Archivo-800.ttf", {"wght": 800, "wdth": 100})],
    },
    {
        "dir": "inter",
        "file": "Inter[opsz,wght].ttf",
        "sha256": "29160a80ff49ddcab2c97711247e08b1fab27a484a329ce8b813d820dc559031",
        "instances": [("Inter-700.ttf", {"wght": 700, "opsz": 14})],
    },
    {
        "dir": "sourceserif4",
        "file": "SourceSerif4[opsz,wght].ttf",
        "sha256": "97b2d4da6e3cb494b5a1e66ae176914d852ccabef49e0c02c0df25f3e39aca0b",
        "instances": [("SourceSerif4-600-opsz60.ttf", {"wght": 600, "opsz": 60})],
    },
    {
        "dir": "fraunces",
        "file": "Fraunces[SOFT,WONK,opsz,wght].ttf",
        "sha256": "177ff6c0f14e5550a3c624247cd1189611d4eb65d000b14944c63d967958abbb",
        "instances": [
            (f"Fraunces-600-opsz{size}.ttf", {"wght": 600, "opsz": size, "SOFT": 0, "WONK": 0})
            for size in (60, 72, 84)
        ],
    },
    {
        "dir": "sora",
        "file": "Sora[wght].ttf",
        "sha256": "84ff7096ae3ec6c8be47d906d1a0ba4de7f2ce78c615275c77301964a316e16c",
        "instances": [("Sora-700.ttf", {"wght": 700})],
    },
    {
        "dir": "cardo",
        "file": "Cardo-Bold.ttf",
        "sha256": "6c9383b1471936ee83b08b67bf79f0ed92bee3d5e8363ec3ba21309d5a272e36",
        "instances": [("Cardo-Bold.ttf", {})],
    },
    {
        "dir": "intertight",
        "file": "InterTight[wght].ttf",
        "sha256": "b81b73dcb64df3c230cabade7df6c5773bf863233f24c9ee51087519f1f88b6f",
        "instances": [("InterTight-700.ttf", {"wght": 700})],
    },
    {
        "dir": "jetbrainsmono",
        "file": "JetBrainsMono[wght].ttf",
        "sha256": "48715a42ec242c21e9f02692891e147d022299a52e48d5e413e1a942193ffeda",
        "instances": [("JetBrainsMono-700.ttf", {"wght": 700})],
    },
    {
        "dir": "roboto",
        "file": "Roboto[wdth,wght].ttf",
        "sha256": "d7598e12c5dbef095ff8272cfc55da0250bd07fbdecbac8a530b9b277872a134",
        "instances": [("Roboto-300.ttf", {"wght": 300, "wdth": 100})],
    },
    {
        "dir": "gelasio",
        "file": "Gelasio[wght].ttf",
        "sha256": "4daecea457258c9ebeb8bc99ed3fd24353618bfad3ea4b93fa0b5d0468fc04e4",
        "instances": [("Gelasio-400.ttf", {"wght": 400}), ("Gelasio-700.ttf", {"wght": 700})],
    },
]
DEJAVU = {
    "archive_sha256": "fa9ca4d13871dd122f61258a80d01751d603b4d3ee14095d65453b4e846e17d7",
    "member": "dejavu-fonts-ttf-2.37/ttf/DejaVuSansMono-Bold.ttf",
    "out": "DejaVuSansMono-Bold.ttf",
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(url: str, expected: str | None = None) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as response:  # noqa: S310 - pinned https addresses above
        data = response.read()
    if expected and sha256(data) != expected:
        raise SystemExit(
            f"vendor-link-preview-fonts: {url} is not the file that was read: {sha256(data)}"
        )
    return data


def instance(source: bytes, axes: dict[str, float]) -> bytes:
    """`source` pinned at `axes`: a static font, written without a new timestamp so the bytes repeat."""
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer

    font = TTFont(io.BytesIO(source), recalcTimestamp=False)
    static = instancer.instantiateVariableFont(font, axes, inplace=False)
    if "fvar" in static:
        raise SystemExit(f"vendor-link-preview-fonts: an axis is still free after pinning {axes}")
    out = io.BytesIO()
    static.save(out)
    return out.getvalue()


def build() -> dict:
    import fontTools

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "licences").mkdir(exist_ok=True)
    rows = []
    for font in FONTS:
        quoted = urllib.parse.quote(font["file"])
        source = fetch(f"{GOOGLE_FONTS}/{font['dir']}/{quoted}", font["sha256"])
        licence = fetch(f"{GOOGLE_FONTS}/{font['dir']}/OFL.txt")
        licence_file = f"licences/{font['dir']}-OFL.txt"
        (OUT / licence_file).write_bytes(licence)
        for name, axes in font["instances"]:
            data = instance(source, axes) if axes else source
            (OUT / name).write_bytes(data)
            rows.append(
                {
                    "file": name,
                    "sha256": sha256(data),
                    "source": f"{GOOGLE_FONTS}/{font['dir']}/{quoted}",
                    "source_sha256": font["sha256"],
                    "made": f"pinned at {axes} with fontTools {fontTools.version}"
                    if axes
                    else "copied unchanged",
                    "licence": OFL,
                    "licence_file": licence_file,
                    "licence_url": f"{GOOGLE_FONTS_PAGE}/{font['dir']}/OFL.txt",
                    "licence_read": LICENCE_READ,
                    "copyright": licence.decode("utf-8").splitlines()[0].strip(),
                }
            )
            print(f"wrote {name} ({len(data)} bytes)")
    archive = fetch(DEJAVU_ARCHIVE, DEJAVU["archive_sha256"])
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:bz2") as tar:
        member = tar.extractfile(DEJAVU["member"])
        if member is None:
            raise SystemExit(
                "vendor-link-preview-fonts: the DejaVu archive has no DejaVuSansMono-Bold.ttf"
            )
        data = member.read()
    (OUT / DEJAVU["out"]).write_bytes(data)
    licence = fetch(DEJAVU_LICENCE)
    (OUT / "licences" / "dejavu-LICENSE.txt").write_bytes(licence)
    rows.append(
        {
            "file": DEJAVU["out"],
            "sha256": sha256(data),
            "source": f"{DEJAVU_ARCHIVE}#{DEJAVU['member']}",
            "source_sha256": DEJAVU["archive_sha256"],
            "made": "copied unchanged",
            "licence": "Bitstream Vera Fonts Copyright; DejaVu changes are in the public domain",
            "licence_file": "licences/dejavu-LICENSE.txt",
            "licence_url": "https://github.com/dejavu-fonts/dejavu-fonts/blob/version_2_37/LICENSE",
            "licence_read": LICENCE_READ,
            "copyright": "Copyright (c) 2003 by Bitstream, Inc. All Rights Reserved.",
        }
    )
    print(f"wrote {DEJAVU['out']} ({len(data)} bytes)")
    return {
        "note": "Written by scripts/vendor-link-preview-fonts.py. Do not edit by hand.",
        "fonts": rows,
    }


def check() -> int:
    manifest = json.loads((OUT / "FONTS.json").read_text(encoding="utf-8"))
    listed = {row["file"]: row for row in manifest["fonts"]}
    present = {path.name for path in OUT.glob("*.ttf")}
    faults = [f"{name}: bundled and not in FONTS.json" for name in sorted(present - set(listed))]
    for name, row in sorted(listed.items()):
        path = OUT / name
        if not path.is_file():
            faults.append(f"{name}: in FONTS.json and not bundled")
        elif sha256(path.read_bytes()) != row["sha256"]:
            faults.append(f"{name}: is not the file FONTS.json records")
        if not (OUT / row["licence_file"]).is_file():
            faults.append(f"{name}: its licence file is missing: {row['licence_file']}")
    for fault in faults:
        print(f"FAULT {fault}", file=sys.stderr)
    print(
        f"link_preview_fonts={'FAIL' if faults else 'OK'} fonts={len(listed)} faults={len(faults)}"
    )
    return 1 if faults else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    manifest = build()
    (OUT / "FONTS.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return check()


if __name__ == "__main__":
    sys.exit(main())
