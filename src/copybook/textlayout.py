"""The index pages for the direct PDF engine, laid out the way LaTeX sets them.

:func:`copybook.tex.index_tex` typesets the index as a centred title and a
``multicols`` environment of letter headings and entries. This module copies
the parts of TeX's behaviour that decide where each line lands:

* the title's baseline sits at its height below the top of the text area
  (it is taller than \\topskip), and the columns start below the space that
  ``center``, ``\\vspace{1mm}`` and ``multicols`` add;
* lines are \\baselineskip apart, letters add 1.4ex above and 0.3ex below;
* a column ends at the last line that fits (a letter never ends a column),
  glue at the top of a column is dropped and the first baseline is \\topskip
  down;
* full pages are filled column by column; the last page is balanced with
  multicol's algorithm (start height, then 1 pt steps, natural first column);
* an entry that is too wide breaks between its characters, later lines
  indented by 1.5em; ``\\dotfill`` leaders run to the right-aligned page number.

Dimensions are TeX points unless a name says otherwise.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from copybook.display import IndexBlock
from copybook.fonts import LM_BOLD_12, Line, TextShaper, latin_modern, latin_modern_for

TEX_MM = 72.27 / 25.4
SP = 65536


def mm_pt(v: float) -> float:
    return v * TEX_MM


# LaTeX article class, 10 pt
TOPSKIP = 10.0
MAXDEPTH = 5.0
LINESKIP = 1.0
TOPSEP_TOTAL = 8.0 + 2.0  # \topsep + \partopsep after \end{center}
MULTICOLSEP = 12.0
COLUMNSEP = mm_pt(5)
UNDERSHOOT = 2.0  # \multicolundershoot

TITLE_SIZE = mm_pt(6)
ENTRY_SIZE = mm_pt(3.3)
ENTRY_SKIP = mm_pt(4.3)  # \baselineskip of the entries
LETTER_SIZE = 12.0  # \large


@dataclass
class Placed:
    """A shaped piece of a line and its offset from the line's start (pt)."""

    line: Line
    x: float


@dataclass
class VLine:
    """One line in a column: what to draw and the vertical glue rules around it."""

    parts: list[Placed]
    height: float
    depth: float
    space_before: float = 0.0  # \addvspace above (dropped at the top of a column)
    space_after: float = 0.0  # \addvspace below
    break_after: bool = True  # False after a letter heading (\nobreak)
    dots: tuple[float, float, float] | None = None  # leaders: start, end, box width


@dataclass
class Column:
    lines: list[VLine]
    baselines: list[float] = field(default_factory=list)  # from the column top


@dataclass
class IndexPage:
    """Everything an index page shows, positions in pt from the top-left of the text area."""

    title: tuple[Line, float, float] | None
    columns: list[tuple[float, float, Column]]  # (x, top, column)


# ---------------------------------------------------------------------------
# Lines
# ---------------------------------------------------------------------------


def _box(line: Line) -> tuple[float, float]:
    return line.height, line.depth


def _entry_lines(reading: str, chars: str, page: int, width: float, shaper: TextShaper) -> list[VLine]:
    size = ENTRY_SIZE
    font = latin_modern_for(size)
    em = size
    head = shaper.latin_word(reading, size, font)
    number = shaper.latin_word(str(page), size, font)
    char_lines = [shaper.cjk_char(ch, size) for ch in chars]
    dot = shaper.latin_word(".", size, font)
    dot_box = 0.44 * em

    lines: list[list[Placed]] = []
    current: list[Placed] = [Placed(head, 0.0)]
    x = head.width + em / 2  # \enspace
    indent = 1.5 * em
    for i, cl in enumerate(char_lines):
        last = i == len(char_lines) - 1
        need = cl.width + (number.width if last else 0.0)
        if x + need > width + 1e-6 and len(current) > (1 if not lines else 0) and x > (indent if lines else 0):
            lines.append(current)
            current = []
            x = indent
        current.append(Placed(cl, x))
        x += cl.width
    out = []
    for parts in lines:
        # A full line is justified: xeCJK's glue between the characters stretches evenly.
        cjk = parts[1:] if parts[0].line is head else parts
        end = cjk[-1].x + cjk[-1].line.width
        if len(cjk) > 1 and end < width:
            extra = (width - end) / (len(cjk) - 1)
            for k, part in enumerate(cjk):
                part.x += k * extra
        h = max(p.line.height for p in parts)
        d = max(p.line.depth for p in parts)
        out.append(VLine(parts, h, d))
    # last line: characters, \dotfill, page number flush right
    number_x = width - number.width
    current.append(Placed(number, number_x))
    h = max(p.line.height for p in current)
    d = max(p.line.depth for p in current)
    out.append(VLine(current, max(h, dot.height), d, dots=(x, number_x, dot_box)))
    return out


def _letter_line(letter: str, shaper: TextShaper) -> VLine:
    line = shaper.latin_word(letter, LETTER_SIZE, latin_modern(LM_BOLD_12))
    ex = _ex(ENTRY_SIZE)
    h, d = _box(line)
    return VLine([Placed(line, 0.0)], h, d, space_before=1.4 * ex, space_after=0.3 * ex, break_after=False)


def _ex(size: float) -> float:
    font = latin_modern_for(size)
    return font.tt["OS/2"].sxHeight * size / font.upem


def index_lines(index: IndexBlock, width: float, shaper: TextShaper) -> list[VLine]:
    lines: list[VLine] = []
    for letter, entries in index.groups:
        lines.append(_letter_line(letter, shaper))
        for e in entries:
            lines += _entry_lines(e.reading, e.chars, e.page, width, shaper)
    return lines


# ---------------------------------------------------------------------------
# Columns and pages
# ---------------------------------------------------------------------------


def _gap(prev: VLine, line: VLine) -> float:
    """Baseline to baseline distance between consecutive lines in a column."""
    skip = ENTRY_SKIP - prev.depth - line.height
    interline = skip if skip >= 0 else LINESKIP
    return prev.depth + max(prev.space_after, line.space_before) + interline + line.height


def _set_column(lines: list[VLine]) -> Column:
    col = Column(lines)
    y = max(TOPSKIP, lines[0].height) if lines else 0.0
    for i, line in enumerate(lines):
        if i:
            y += _gap(lines[i - 1], line)
        col.baselines.append(y)
    return col


def _height(lines: list[VLine]) -> float:
    """Natural height of a column box (to the last baseline, depth beyond \\maxdepth included)."""
    if not lines:
        return 0.0
    col = _set_column(lines)
    return col.baselines[-1] + max(0.0, lines[-1].depth - MAXDEPTH)


def _split(lines: list[VLine], height: float) -> int:
    """\\vsplit: how many lines go into a column of ``height`` (the last legal break that fits)."""
    best = 0
    y = None
    for i, line in enumerate(lines):
        y = max(TOPSKIP, line.height) if i == 0 else y + _gap(lines[i - 1], line)
        if y + max(0.0, line.depth - MAXDEPTH) > height + 1e-9:
            break
        if line.break_after or i == len(lines) - 1:
            best = i + 1
    if best == 0 and lines:  # nothing fits: TeX puts the first piece in anyway (overfull)
        best = 1
        while best < len(lines) and not lines[best - 1].break_after:
            best += 1
    return best


def _fill(lines: list[VLine], height: float, columns: int) -> tuple[list[list[VLine]], list[VLine]]:
    cols = []
    rest = lines
    for _ in range(columns):
        n = _split(rest, height)
        cols.append(rest[:n])
        rest = rest[n:]
    return cols, rest


def _balance(lines: list[VLine], columns: int) -> list[list[VLine]]:
    """multicol's \\balance@columns for the material on the last page."""
    total = _height(lines) + lines[-1].depth if lines else 0.0
    per = int(total * SP) // columns
    bs = int(ENTRY_SKIP * SP)
    count = per // bs
    dimen = count * bs + int(TOPSKIP * SP)
    if dimen > per:
        dimen -= bs
    dimen = max(dimen, int(TOPSKIP * SP))
    last_try = -SP
    for _ in range(100000):
        h = dimen / SP
        cols, rest = _fill(lines, h, columns - 1)
        cols.append(rest)
        too_bad = _height(rest) > h + 1e-9
        natural_first = int(round(_height(cols[0]) * SP))
        if natural_first < dimen and natural_first > last_try:
            too_bad = True
            dimen = last_try = natural_first
            dimen -= SP
        if not too_bad:
            return cols
        dimen += SP
    raise AssertionError("index balancing did not converge")


def layout_index_pages(index: IndexBlock, text_width: float, text_height: float, shaper: TextShaper) -> list[IndexPage]:
    columns = index.columns
    col_width = (text_width - (columns - 1) * COLUMNSEP) / columns
    title = shaper.line(index.title, TITLE_SIZE)
    title_baseline = max(TOPSKIP, title.height)
    # \begin{center} ... \end{center}\vspace{1mm}, then multicols: \multicolsep, and
    # the column box follows the saved partial page with \lineskip between them.
    partial = title_baseline + title.depth + TOPSEP_TOTAL + mm_pt(1) + MULTICOLSEP
    room = text_height - partial
    top = partial + LINESKIP

    lines = index_lines(index, col_width, shaper)
    pages: list[IndexPage] = []
    first = True
    while True:
        cols, rest = _fill(lines, room, columns)
        if not rest:
            cols = _balance(lines, columns) if lines else [[] for _ in range(columns)]
        page = IndexPage((title, (text_width - title.width) / 2, title_baseline) if first else None, [])
        for i, col in enumerate(cols):
            page.columns.append((i * (col_width + COLUMNSEP), top, _set_column(col)))
        pages.append(page)
        if not rest:
            return pages
        lines = rest
        first = False
        room, top = text_height, 0.0


# ---------------------------------------------------------------------------
# Glue to the PDF engine
# ---------------------------------------------------------------------------


def layout_index(index: IndexBlock, doc, shaper: TextShaper) -> list[IndexPage]:
    """Index pages for ``doc`` (a :class:`copybook.tex.Document`)."""
    from copybook.tex import mm as fmt

    p = doc.page
    w, h = doc.page.size
    left = float(fmt(p.border))
    top = float(fmt(p.border + p.header))
    bottom = float(fmt(p.border + p.footer))
    text_width = mm_pt(float(fmt(w)) - 2 * left)
    text_height = mm_pt(float(fmt(h)) - top - bottom)
    return layout_index_pages(index, text_width, text_height, shaper)


def draw_index_lines(painter, page: IndexPage) -> None:
    """Draw one index page with a :class:`copybook.pdf._Painter`."""
    from copybook.fonts import PT
    from copybook.tex import mm as fmt

    p = painter.doc.page
    x0 = painter.X(float(fmt(p.border)))
    y0 = painter.Y(float(fmt(p.border + p.header)))  # top of the text area, PDF points

    def at(x_pt: float, y_pt: float) -> tuple[float, float]:
        return x0 + x_pt * PT, y0 - y_pt * PT

    if page.title is not None:
        line, x, baseline = page.title
        painter.text(line, *at(x, baseline))
    shaper = painter.shaper
    for cx, ctop, col in page.columns:
        for line, baseline in zip(col.lines, col.baselines):
            for part in line.parts:
                painter.text(part.line, *at(cx + part.x, ctop + baseline))
            if line.dots is not None:
                start, end, box = line.dots
                count = int((end - start) // box) if end > start else 0
                if count:
                    dot = shaper.latin_word(".", ENTRY_SIZE, latin_modern_for(ENTRY_SIZE))
                    offset = start + ((end - start) - count * box) / 2  # \cleaders: centred
                    for k in range(count):
                        x = offset + k * box + (box - dot.width) / 2
                        painter.text(dot, *at(cx + x, ctop + baseline))
