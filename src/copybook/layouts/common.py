"""Pieces shared by the character layouts: glyph placement and the index."""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from copybook.display import FontGlyph, IndexBlock, IndexEntry, QRCode, StrokeGlyph, StrokeOrder, TextLine
from copybook.entries import Entry
from copybook.geometry import Grid
from copybook.glyphs import GlyphCache, number_positions, shade_inks, stroke_colours
from copybook.settings import GlyphSettings
from copybook.tex import INDEX_PREAMBLE, index_tex  # noqa: F401 - INDEX_PREAMBLE re-exported

# Typeface glyphs fill more of their em than Make Me a Hanzi outlines do;
# shrinking them keeps font fallbacks the same size as their neighbours.
_FONT_SIZE = 0.9


class GlyphPainter:
    """Makes the display items that draw characters, from stroke data or the font.

    It also knows where the TeX engine finds glyph PDFs (``cache``, ``include``).
    """

    def __init__(self, settings: GlyphSettings, cache_dir: Path | None, build_dir: Path | None):
        self.settings = settings
        self.build_dir = Path(build_dir) if build_dir is not None else None
        self.cache = GlyphCache(Path(cache_dir) / "glyphs", settings.align) if cache_dir is not None else None

    def _uses_strokes(self, entry: Entry) -> bool:
        return self.settings.source == "strokes" and entry.strokes is not None

    def include(self, path: Path, options: str) -> str:
        rel = Path(os.path.relpath(path.resolve(), self.build_dir.resolve())).as_posix()
        return f"\\includegraphics[{options}]{{{rel}}}"

    def glyph(
        self, entry: Entry, cx: float, cy: float, cell: float, ink: float = 100.0, shade: bool = False, model: bool = False
    ):
        """A character centred on (cx, cy) in a cell of side ``cell``.

        A ``model`` character (the one to copy, not a tracing copy) takes the
        stroke colours and numbers when they are switched on; a colour mode
        replaces the shading.
        """
        s = self.settings
        size = cell * s.scale
        if not self._uses_strokes(entry):
            return FontGlyph(entry.char, cx, cy, size * _FONT_SIZE, ink)
        n = len(entry.strokes)
        colours = stroke_colours(n, s.colours, entry.groups) if model else None
        if colours is not None:
            inks, kind = (ink,) * n, s.colours
        elif shade:
            inks, kind = tuple(shade_inks(n, s.shade_step, s.shade_min_ink)), "shaded"
        else:
            inks, kind = (ink,) * n, ("solid" if ink >= 100 else f"ink{ink:g}")
        numbers = None
        if model and s.numbers and entry.medians and len(entry.medians) == n:
            numbers = number_positions(entry.strokes, entry.medians, s.align)
            kind += "-numbered"
        return StrokeGlyph(entry.char, entry.strokes, inks, kind, s.align, cx, cy, size, colours, numbers)

    def stroke_order(self, entry: Entry, height: float, max_width: float) -> StrokeOrder | None:
        """Stroke-by-stroke build-up strip (None without stroke data)."""
        if entry.strokes is None:
            return None
        return StrokeOrder(entry.char, entry.strokes, self.settings.align, height, max_width)


# ---------------------------------------------------------------------------
# Geometry sidecar records and the cover page
# ---------------------------------------------------------------------------


def cell_record(grid: Grid, row: int, col: int, char: str | None = None, pinyin: str | None = None, **extra) -> dict:
    x, y = grid.cell_origin(row, col)
    return {
        "row": row,
        "col": col,
        "x": round(x, 3),
        "y": round(y, 3),
        "size": round(grid.cell, 3),
        "char": char,
        "pinyin": pinyin,
        **extra,
    }


def page_record(grid: Grid, cells: list[dict]) -> dict:
    """Sidecar entry for one grid page: the cells' bounding box and every cell."""
    left, top = grid.x0, grid.row_top(0)
    right, bottom = grid.x0 + grid.width, grid.row_top(grid.rows - 1) + grid.cell
    area = [[left, top], [right, top], [right, bottom], [left, bottom]]
    return {"grid_area": [[round(v, 3) for v in p] for p in area], "cells": cells}


@dataclass(frozen=True)
class Cover:
    title: str
    subtitle: str
    qr_payload: str


def cover_commands(cover: Cover, page_width: float, qr_size: float = 20.0) -> list:
    cx = page_width / 2
    return [
        TextLine(cover.title, cx, 60, 9, 11, fmt="g"),
        TextLine(cover.subtitle, cx, 74, 3.5, 4.5, fmt="g"),
        QRCode(cover.qr_payload, cx - qr_size / 2, 90, qr_size),
    ]


# ---------------------------------------------------------------------------
# Index
# ---------------------------------------------------------------------------

def index_block(located: Iterable[tuple[Entry, int]], title: str, columns: int) -> IndexBlock:
    """Dictionary-style index: one line per reading and page, grouped by initial letter.

    ``ān  安按案 .... 1`` - characters sharing a reading on the same page are
    listed together, which roughly halves the length of the index.
    """
    items = sorted(located, key=lambda item: item[0].sort_key())
    groups = []
    for letter, by_letter in groupby(items, key=lambda item: item[0].initial if item[0].readings else "?"):
        entries = tuple(
            IndexEntry(reading, "".join(entry.char for entry, _ in group), page)
            for (reading, page), group in groupby(by_letter, key=lambda item: (item[0].reading, item[1]))
        )
        groups.append((letter, entries))
    return IndexBlock(title, columns, tuple(groups))


def render_index(located: Iterable[tuple[Entry, int]], title: str, columns: int) -> str:
    """The index as TeX (see :func:`index_block`)."""
    return index_tex(index_block(located, title, columns))
