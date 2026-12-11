"""Assemble the web app into a static site folder (default ``_site``).

    uv run python tools/build_web.py [--out _site]

Steps, all repeatable (downloads are pinned by version and SHA-256 and kept
in ``.cache/web``):

1. copy ``web/`` (the page, the app and the worker);
2. build the copybook wheel and copy the pure-Python wheels it needs
   (fontTools, pypdf, segno) at the versions in ``uv.lock``;
3. copy Pyodide (the npm package: interpreter, standard library) and its
   MPL-2.0 licence;
4. cut LXGW WenKai and LXGW WenKai TC into pieces by code point, so a book
   fetches only the pieces for the characters it prints (zlib-compressed
   TrueType, with the SIL Open Font License beside them);
5. cut the Make Me a Hanzi readings and stroke outlines into shards the same
   way (zlib-compressed JSON, with their licences beside them);
6. write ``manifest.json``, which tells the worker what to load.

Nothing here is committed: the Pages workflow runs this script on every deploy.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache" / "web"

PYODIDE_VERSION = "314.0.8"
PYODIDE_TGZ = (
    f"https://registry.npmjs.org/pyodide/-/pyodide-{PYODIDE_VERSION}.tgz",
    "9a52704e0ae5b07aaacb8e4fed9f1658e8024694a078695ea45ac79dee4cefcb",
)
PYODIDE_LICENSE = (
    f"https://raw.githubusercontent.com/pyodide/pyodide/{PYODIDE_VERSION}/LICENSE",
    "1f256ecad192880510e84ad60474eab7589218784b9a50bc7ceee34c2b91f1d5",
)
PYODIDE_FILES = (
    "pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json", "package.json",
)

# Fonts shipped with the site: (id, family name the form shows, font URL, SHA-256, licence URL, SHA-256)
FONTS = [
    (
        "lxgw-wenkai", "LXGW WenKai",
        "https://github.com/lxgw/LxgwWenKai/releases/download/v1.530/LXGWWenKai-Regular.ttf",
        "2d73eea94ad808999d90c0000c239a84a33b09d4bc6ab6c5b8bbf1eda8a7fc8b",
        "https://raw.githubusercontent.com/lxgw/LxgwWenKai/v1.530/OFL.txt",
        "1a25e35da1031c6c3436fde545bb9cb5aca954e9873afe510c834b8b79bd21a0",
    ),
    (
        "lxgw-wenkai-tc", "LXGW WenKai TC",
        "https://github.com/lxgw/LxgwWenkaiTC/releases/download/v1.530/LXGWWenKaiTC-Regular.ttf",
        "6662480a3f95b4a90c80b189c679617a48adce3a505118a6af63ce5a482b83fa",
        "https://raw.githubusercontent.com/lxgw/LxgwWenkaiTC/v1.530/OFL.txt",
        "1a13783bf4337242834b60309cdcdbeb566ae3f923576fdbba8b78db9d174def",
    ),
]

# Make Me a Hanzi at a fixed commit: readings (LGPL) and stroke outlines (Arphic Public License).
MMAH = "https://raw.githubusercontent.com/skishore/makemeahanzi/bddc96d41bef78427ed0e034e9f7e31d71fd1b92"
HANZI_DATA = {  # file in the site's data/ folder: (URL, SHA-256)
    "dictionary.jsonl": (f"{MMAH}/dictionary.txt", "744bb05d5b0742e9ee35c37791f94d56a173349b3367569e7ca11e510364d203"),
    "graphics.jsonl": (f"{MMAH}/graphics.txt", "a28c478b5178e98f67f510b2d52fde08a69dc664654ef43498253b9b764d46ee"),
}
HANZI_LICENCES = {
    "COPYING": (f"{MMAH}/COPYING", "26fa6b699b32401de4b75a4af574c2e0a99b3df6cb12df9313d257ee4634359c"),
    "ARPHICPL.TXT": (f"{MMAH}/APL/english/ARPHICPL.TXT", "3a5e90c0957524a89e48203febcd4492ca4393678abaa7e5b4d70f3ff32b386d"),
    "LGPL": (f"{MMAH}/LGPL", "eeb6fd06beac4a94a12ffb66876ecd6af68d5b6f38650d5f11aa90125933098b"),
}
GLYPHS_PER_PIECE = 400  # about 100-150 KB of TrueType per piece before compression

WHEELS = ("fonttools", "pypdf", "segno")


def fetch(url: str, sha256: str) -> bytes:
    """Download ``url`` once into the cache and check its hash."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{sha256[:16]}-{url.rsplit('/', 1)[1]}"
    if not path.is_file():
        print(f"downloading {url}")
        with urllib.request.urlopen(url) as response:  # noqa: S310 - fixed https URLs
            data = response.read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != sha256:
            sys.exit(f"{url}: SHA-256 {digest} does not match the pinned {sha256}")
        path.write_bytes(data)
    return path.read_bytes()


def locked_wheels() -> list[tuple[str, str]]:
    """(url, sha256) of the pure-Python wheel of each dependency, as pinned in uv.lock."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    out = []
    for package in lock["package"]:
        if package["name"] in WHEELS:
            wheels = [w for w in package.get("wheels", []) if w["url"].endswith("-py3-none-any.whl")]
            if not wheels:
                sys.exit(f"uv.lock has no pure-Python wheel for {package['name']}")
            out.append((wheels[0]["url"], wheels[0]["hash"].removeprefix("sha256:")))
    if len(out) != len(WHEELS):
        sys.exit(f"uv.lock is missing one of {WHEELS}")
    return out


def build_wheels(out: Path) -> list[str]:
    wheels = out / "wheels"
    wheels.mkdir(parents=True)
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(wheels)], cwd=ROOT, check=True)
    for url, sha in locked_wheels():
        (wheels / url.rsplit("/", 1)[1]).write_bytes(fetch(url, sha))
    return sorted(f"wheels/{p.name}" for p in wheels.glob("*.whl"))


def copy_pyodide(out: Path) -> None:
    target = out / "pyodide"
    target.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(fetch(*PYODIDE_TGZ)), mode="r:gz") as tar:
        for name in PYODIDE_FILES:
            member = tar.extractfile(f"package/{name}")
            if member is None:
                sys.exit(f"Pyodide package has no {name}")
            (target / name).write_bytes(member.read())
    (target / "LICENSE").write_bytes(fetch(*PYODIDE_LICENSE))


def font_pieces(font_bytes: bytes, target: Path, family: str) -> dict:
    """Cut a font into pieces of about GLYPHS_PER_PIECE characters each, by code point."""
    from fontTools import subset
    from fontTools.ttLib import TTFont

    font = TTFont(io.BytesIO(font_bytes), recalcTimestamp=False)
    codepoints = sorted(font.getBestCmap())
    pieces = []
    for start in range(0, len(codepoints), GLYPHS_PER_PIECE):
        chunk = codepoints[start:start + GLYPHS_PER_PIECE]
        options = subset.Options()
        options.layout_features = []
        options.hinting = False
        options.notdef_outline = True
        options.name_IDs = ["*"]
        options.name_languages = ["*"]
        options.recalc_timestamp = False
        sub = TTFont(io.BytesIO(font_bytes), recalcTimestamp=False)
        subsetter = subset.Subsetter(options)
        subsetter.populate(unicodes=chunk)
        subsetter.subset(sub)
        buffer = io.BytesIO()
        sub.save(buffer)
        name = f"{len(pieces):03d}.ttf.z"
        (target / name).write_bytes(zlib.compress(buffer.getvalue(), 9))
        pieces.append([chunk[0], chunk[-1], name])
    return {"name": family, "pieces": pieces}


def build_fonts(out: Path) -> dict:
    fonts = {}
    for font_id, family, url, sha, licence_url, licence_sha in FONTS:
        target = out / "fonts" / font_id
        target.mkdir(parents=True)
        print(f"cutting {family} into pieces")
        index = font_pieces(fetch(url, sha), target, family)
        (target / "index.json").write_text(json.dumps(index, separators=(",", ":")), encoding="utf-8")
        (target / "OFL.txt").write_bytes(fetch(licence_url, licence_sha))
        fonts[family] = f"fonts/{font_id}/"
    return fonts


def build_hanzi_data(out: Path) -> str:
    """Cut the character data into shards the page loads as it needs them."""
    import tempfile

    from copybook.data import write_shards

    target = out / "data"
    with tempfile.TemporaryDirectory() as tmp:
        for name, (url, sha) in HANZI_DATA.items():
            (Path(tmp) / name).write_bytes(fetch(url, sha))
        print(f"cutting the character data into {write_shards(Path(tmp), target)} shards")
    for name, (url, sha) in HANZI_LICENCES.items():
        (target / name).write_bytes(fetch(url, sha))
    return "data/"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "_site")
    args = parser.parse_args(argv)
    out = args.out.resolve()
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "web", out)
    manifest = {
        "pyodide": "pyodide/",
        "wheels": build_wheels(out),
        "fonts": build_fonts(out),
        "default_font": FONTS[0][1],
        "data": build_hanzi_data(out),
    }
    copy_pyodide(out)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"wrote {out} ({size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
