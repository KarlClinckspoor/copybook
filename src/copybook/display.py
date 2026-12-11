"""The display list: what goes on each page, independent of the output engine.

Layouts describe pages with these items; :mod:`copybook.tex` turns them into
TikZ for XeLaTeX and :mod:`copybook.pdf` draws them straight into a PDF.
Coordinates are millimetres from the top-left corner of the page, y down,
as in :mod:`copybook.geometry`. Ink is a percentage (100 = black); stroke
glyphs can also carry RGB colours (the colour modes).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class GridDrawing:
    """The empty grid registered under ``name`` with ``Document.define_grid``."""

    name: str


@dataclass(frozen=True)
class StrokeGlyph:
    """A Make Me a Hanzi character: a square of side ``size`` centred on (cx, cy)."""

    char: str
    strokes: tuple[str, ...]
    inks: tuple[float, ...]  # one ink level per stroke
    kind: str  # cache name: "solid", "ink18", "shaded", "parts", ...
    align: str
    cx: float
    cy: float
    size: float
    colours: tuple[tuple[float, float, float], ...] | None = None  # RGB per stroke, replaces the inks
    numbers: tuple[tuple[float, float], ...] | None = None  # where each stroke's number goes (source units)


@dataclass(frozen=True)
class FontGlyph:
    """A character typeset with the CJK font, its em square centred on (cx, cy)."""

    char: str
    cx: float
    cy: float
    size: float  # font size in mm
    ink: float = 100.0


@dataclass(frozen=True)
class TextLine:
    """One line of text (Latin and CJK mixed), centred on (x, y).

    ``fmt`` only affects how the TeX writer prints the sizes ("fixed": two
    decimals, "g": shortest form), so the generated TeX stays as it was.
    """

    text: str
    x: float
    y: float
    size: float  # mm
    leading: float  # mm
    fmt: str = "fixed"


@dataclass(frozen=True)
class RunningHead:
    """The pinyin range of a page: "ā – bàn" (``last`` None for a single reading)."""

    first: str
    last: str | None = None


@dataclass(frozen=True)
class QRCode:
    payload: str
    x: float  # top-left corner of the code, quiet zone excluded
    y: float
    size: float


@dataclass(frozen=True)
class StrokeOrder:
    """Inline strip of stroke-by-stroke frames, scaled to fit ``height`` x ``max_width``."""

    char: str
    strokes: tuple[str, ...]
    align: str
    height: float
    max_width: float


@dataclass(frozen=True)
class RowLabel:
    """Rows book band: readings, the grey stroke count ("8画") and the stroke-order strip."""

    readings: str
    stroke_count: int | None
    strip: StrokeOrder | None
    x: float  # left end of the baseline
    baseline: float
    size: float  # mm


Item = GridDrawing | StrokeGlyph | FontGlyph | TextLine | QRCode | RowLabel


# ---------------------------------------------------------------------------
# Document structure
# ---------------------------------------------------------------------------


@dataclass
class Page:
    items: list = field(default_factory=list)  # display items, or raw TeX strings
    header: RunningHead | str | None = None
    record: dict | None = None  # geometry sidecar entry for grid pages
    cover: bool = False  # unnumbered; page numbering restarts after it


@dataclass(frozen=True)
class FrontMatter:
    """Roman page numbers from here on."""


@dataclass(frozen=True)
class MainMatter:
    """Arabic numbers from 1; after front matter page 1 is a right-hand page."""

    after_front_matter: bool


@dataclass(frozen=True)
class IndexEntry:
    reading: str
    chars: str
    page: int


@dataclass(frozen=True)
class IndexBlock:
    """Dictionary-style index: (letter, entries) groups in multiple columns."""

    title: str
    columns: int
    groups: tuple[tuple[str, tuple[IndexEntry, ...]], ...]
