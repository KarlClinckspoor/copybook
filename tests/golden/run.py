"""Build every golden case with both engines and compare them pixel by pixel.

    uv run python tests/golden/run.py [--font PATH] [--out DIR] [--only NAME ...]

The CJK font defaults to $COPYBOOK_TEST_FONT, then AR PL UKai (fonts-arphic-ukai).
XeLaTeX references are cached in DIR/ref and rebuilt when the case changes.
Exit status 1 when a page is outside the limits.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from cases import BY_NAME, CASES, Case  # noqa: E402
from compare import compare  # noqa: E402

DPI = 300
PX_PER_MM = DPI / 25.4
DEFAULT_FONT = "/usr/share/fonts/truetype/arphic/ukai.ttc"
EPOCH = "1767312000"  # fixed build date, 2026-01-02

# Limits (see the plan): grid pages within one pixel, text pages within half a millimetre.
GRID_TOLERANT_FRACTION = 0.005  # share of ink pixels still >16 grey levels off after a 1 px shift
GRID_OVER_64_FRACTION = 0.0002  # share of ink pixels >64 off after a 1 px shift (hinted page numbers)
GRID_BOX_MM = 0.25
FONT_TOLERANT_FRACTION = 0.03  # font glyphs: TeX embeds hinted fonts, the PDF engine draws outlines
TEXT_BOX_MM = 0.5
TEXT_TOLERANT_FRACTION = 0.15  # catches a missing or moved block of text; small drift is fine


def build(case: Case, engine: str, font: str, out: Path, data_dir: Path) -> Path:
    from copybook.cli import main

    pdf = out / f"{case.name}.pdf"
    args = [
        *case.args, "--font", font, "--engine", engine, "-o", str(pdf),
        "--build-dir", str(out / "build" / case.name), "--cache-dir", str(out / "cache"), "--data-dir", str(data_dir),
    ]
    os.environ["SOURCE_DATE_EPOCH"] = EPOCH
    with contextlib.redirect_stdout(io.StringIO()):
        if main(args) != 0:
            raise RuntimeError(f"{case.name}: build failed with {engine}")
    return pdf


def case_key(case: Case, font: str) -> str:
    import copybook

    blob = json.dumps([case.args, font, copybook.__version__, Path(font).stat().st_size if Path(font).exists() else 0])
    return hashlib.sha1(blob.encode()).hexdigest()[:12]


def reference(case: Case, font: str, out: Path, data_dir: Path) -> Path:
    ref_dir = out / "ref"
    ref_dir.mkdir(parents=True, exist_ok=True)
    stamp = ref_dir / f"{case.name}.key"
    pdf = ref_dir / f"{case.name}.pdf"
    key = case_key(case, font)
    if not (pdf.is_file() and stamp.is_file() and stamp.read_text() == key):
        build(case, "tex", font, ref_dir, data_dir)
        stamp.write_text(key)
    return pdf


def check(case: Case, font: str, out: Path, data_dir: Path, diff_dir: Path | None = None) -> list[str]:
    """Problems found for one case (empty when it passes); prints the per-page numbers."""
    ref = reference(case, font, out, data_dir)
    cand_dir = out / "pdf"
    cand_dir.mkdir(parents=True, exist_ok=True)
    cand = build(case, "pdf", font, cand_dir, data_dir)
    try:
        pages = compare(ref, cand, DPI, diff_dir / case.name if diff_dir else None)
    except ValueError as exc:
        print(f"{case.name}: {exc}")
        return [f"{case.name}: {exc}"]
    problems = []
    for page in pages:
        text = page.page in case.text_pages
        font_page = page.page in case.font_pages
        if text:
            ok = page.box_shift_px <= TEXT_BOX_MM * PX_PER_MM and page.tolerant_fraction <= TEXT_TOLERANT_FRACTION
        elif font_page:
            ok = page.tolerant_fraction <= FONT_TOLERANT_FRACTION and page.box_shift_px <= GRID_BOX_MM * PX_PER_MM
        else:
            ok = (
                page.tolerant_fraction <= GRID_TOLERANT_FRACTION
                and page.tolerant_over_64 <= GRID_OVER_64_FRACTION * page.ink
                and page.box_shift_px <= GRID_BOX_MM * PX_PER_MM
            )
        label = "text" if text else "font" if font_page else "grid"
        print(f"{case.name:24} {label} {'ok  ' if ok else 'FAIL'} {page}")
        if not ok:
            problems.append(f"{case.name} page {page.page} ({label}): {page}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--font", default=os.environ.get("COPYBOOK_TEST_FONT", DEFAULT_FONT))
    parser.add_argument("--out", type=Path, default=Path("output/golden"))
    parser.add_argument("--data-dir", type=Path, default=Path("data/makemeahanzi"))
    parser.add_argument("--diff-dir", type=Path, help="write difference images here")
    parser.add_argument("--only", nargs="+", choices=sorted(BY_NAME))
    args = parser.parse_args(argv)
    cases = [BY_NAME[n] for n in args.only] if args.only else CASES
    problems = []
    for case in cases:
        problems += check(case, args.font, args.out, args.data_dir, args.diff_dir)
    print(f"\n{len(cases)} cases, {len(problems)} pages outside the limits")
    for p in problems:
        print("  " + p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
