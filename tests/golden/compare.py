"""Pixel comparison of two PDFs, page by page (needs poppler's pdftoppm and numpy).

Run as a script to compare two files:

    python tests/golden/compare.py reference.pdf candidate.pdf [--dpi 300] [--diff-dir out/]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

INK = 250  # grey level below which a pixel counts as ink


def read_pgm(path: Path) -> np.ndarray:
    data = path.read_bytes()
    parts = data.split(maxsplit=4)
    assert parts[0] == b"P5", f"{path} is not a binary PGM"
    width, height, maxval = int(parts[1]), int(parts[2]), int(parts[3])
    assert maxval == 255
    pixels = np.frombuffer(parts[4][: width * height], dtype=np.uint8)
    return pixels.reshape(height, width).astype(np.int16)


def rasterise(pdf: Path, dpi: int, directory: Path) -> list[np.ndarray]:
    prefix = directory / pdf.stem
    subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", str(pdf), str(prefix)], check=True)
    return [read_pgm(p) for p in sorted(directory.glob(f"{pdf.stem}-*.pgm"), key=lambda p: int(p.stem.rsplit("-", 1)[1]))]


def tolerant_diff(a: np.ndarray, b: np.ndarray, radius: int = 1) -> np.ndarray:
    """Per-pixel difference allowing either image to be shifted by up to ``radius`` pixels."""
    best = np.abs(a - b)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx == dy == 0:
                continue
            sb = np.roll(np.roll(b, dy, 0), dx, 1)
            sa = np.roll(np.roll(a, dy, 0), dx, 1)
            best = np.minimum(best, np.minimum(np.abs(a - sb), np.abs(sa - b)))
    return best


def ink_box(img: np.ndarray, mask: np.ndarray | None = None) -> tuple[int, int, int, int] | None:
    ink = img < INK
    if mask is not None:
        ink &= mask
    ys, xs = np.nonzero(ink)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


@dataclass
class PageDiff:
    page: int
    ink: int  # ink pixels in either image
    exact: int  # pixels differing by more than 16 grey levels
    tolerant_max: int  # largest difference after a 1-pixel shift
    tolerant_over_16: int
    tolerant_over_64: int
    box_shift_px: int  # largest move of an edge of the page's ink box

    @property
    def tolerant_fraction(self) -> float:
        return self.tolerant_over_16 / max(self.ink, 1)

    def __str__(self) -> str:
        return (
            f"page {self.page}: ink={self.ink} exact>16={self.exact} | 1px: max={self.tolerant_max} "
            f">16={self.tolerant_over_16} ({100 * self.tolerant_fraction:.3f}% of ink) >64={self.tolerant_over_64} "
            f"| ink box moved {self.box_shift_px}px"
        )


def page_diff(number: int, a: np.ndarray, b: np.ndarray) -> PageDiff:
    if a.shape != b.shape:
        raise ValueError(f"page {number}: sizes differ, {a.shape} vs {b.shape}")
    diff = np.abs(a - b)
    tol = tolerant_diff(a, b)
    box_a, box_b = ink_box(a), ink_box(b)
    if box_a is None or box_b is None:
        shift = 0 if box_a == box_b else 10**6
    else:
        shift = max(abs(p - q) for p, q in zip(box_a, box_b))
    return PageDiff(
        number,
        int(((a < INK) | (b < INK)).sum()),
        int((diff > 16).sum()),
        int(tol.max()),
        int((tol > 16).sum()),
        int((tol > 64).sum()),
        shift,
    )


def compare(reference: Path, candidate: Path, dpi: int = 300, diff_dir: Path | None = None) -> list[PageDiff]:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "a").mkdir()
        (tmp / "b").mkdir()
        pages_a = rasterise(Path(reference), dpi, tmp / "a")
        pages_b = rasterise(Path(candidate), dpi, tmp / "b")
    if len(pages_a) != len(pages_b):
        raise ValueError(f"page count differs: {len(pages_a)} vs {len(pages_b)}")
    out = []
    for number, (a, b) in enumerate(zip(pages_a, pages_b), start=1):
        out.append(page_diff(number, a, b))
        if diff_dir is not None:
            diff_dir.mkdir(parents=True, exist_ok=True)
            img = (255 - np.clip(np.abs(a - b) * 4, 0, 255)).astype(np.uint8)
            h, w = img.shape
            (diff_dir / f"diff-{number}.pgm").write_bytes(f"P5 {w} {h} 255\n".encode() + img.tobytes())
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--diff-dir", type=Path)
    args = parser.parse_args(argv)
    for page in compare(args.reference, args.candidate, args.dpi, args.diff_dir):
        print(page)
    return 0


if __name__ == "__main__":
    sys.exit(main())
