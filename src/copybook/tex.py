"""LaTeX generation and XeLaTeX compilation.

Every page is drawn with an absolutely positioned TikZ overlay whose
coordinate system is millimetres from the top-left corner, y pointing down,
matching :mod:`copybook.geometry`. Only greyscale (``black!N``) is used.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from copybook import CopybookError
from copybook.display import (
    FontGlyph,
    FrontMatter,
    GridDrawing,
    IndexBlock,
    MainMatter,
    Page,
    QRCode,
    RowLabel,
    RunningHead,
    StrokeGlyph,
    TextLine,
)
from copybook.geometry import Grid, grid_shapes
from copybook.settings import GridSettings, PageSettings

_SPECIAL = {
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "\\": r"\textbackslash{}",
}


def escape(text: str) -> str:
    return "".join(_SPECIAL.get(ch, ch) for ch in str(text).replace("\n", " "))


def mm(value: float) -> str:
    return f"{value:.2f}"


def tex_path(path: Path) -> str:
    """A path LaTeX accepts: forward slashes, no backslashes."""
    return Path(path).resolve().as_posix()


# ---------------------------------------------------------------------------
# Grid drawing
# ---------------------------------------------------------------------------


def _shape(shape: tuple) -> str:
    kind, x1, y1, x2, y2 = shape
    joiner = "--" if kind == "line" else " rectangle "
    return f"({mm(x1)},{mm(y1)}){joiner}({mm(x2)},{mm(y2)})"


def grid_drawing(grid: Grid, style: GridSettings) -> str:
    """TikZ commands for the empty grid; each line style is a single path."""
    shapes = grid_shapes(grid, style)
    out = []
    for name, items in (
        ("cb guide", shapes.guides),
        ("cb box", shapes.boxes),
        ("cb line", shapes.lines),
        ("cb frame", shapes.frame),
    ):
        if items:
            out.append(f"\\draw[{name}] " + " ".join(_shape(i) for i in items) + ";")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Document
# ---------------------------------------------------------------------------


def _ink(ink: float) -> str:
    return "black" if ink >= 100 else f"black!{ink:g}"


def _font_command(font: str) -> str:
    path = Path(font)
    if path.suffix.lower() in {".ttf", ".otf", ".ttc"}:
        if not path.is_file():
            raise CopybookError(f"Font file not found: {font}")
        return f"\\setCJKmainfont[Path={tex_path(path.parent)}/]{{{path.name}}}"
    return f"\\setCJKmainfont{{{font}}}"


class Document:
    """Accumulates pages as a display list; renders a complete XeLaTeX document.

    The same object feeds :func:`copybook.pdf.render_pdf`, the direct PDF engine.
    """

    def __init__(
        self,
        page: PageSettings,
        style: GridSettings,
        font: str,
        page_numbers: bool = True,
        extra_preamble: str = "",
        markers=None,  # copybook.markers.MarkerLayout; the page must already be adjusted for it
        painter=None,  # copybook.layouts.common.GlyphPainter, for stroke glyphs
    ):
        self.page = page
        self.markers = markers
        self.painter = painter
        self.files: dict[str, str] = {}  # extra files written next to main.tex
        self.grid_pages: list[dict] = []  # sidecar records, in page order
        self.has_cover = False
        if markers is not None:
            self.files["aruco.tex"] = markers.tex_definitions()
        self.style = style
        self.font = font
        self.page_numbers = page_numbers
        self.extra_preamble = extra_preamble
        self.grids: dict[str, Grid] = {}
        self.body: list = []  # raw TeX strings and copybook.display structure items
        self._has_front_matter = False

    # -- preamble ----------------------------------------------------------

    def define_grid(self, name: str, grid: Grid) -> GridDrawing:
        """Register the drawing of ``grid``; returns the item that draws it."""
        self.grids[name] = grid
        return GridDrawing(name)

    @property
    def grid_macros(self) -> dict[str, str]:
        return {name: grid_drawing(grid, self.style) for name, grid in self.grids.items()}

    def preamble(self) -> str:
        w, h = self.page.size
        p, s = self.page, self.style
        bottom = p.border + p.footer
        footskip = max(p.footer / 2 + 1.0, 1.0)
        if self.markers is not None:  # page number baseline level with the bottom markers
            footskip = self.markers.footer_y + 1.2 - (h - bottom)
        grids = "\n".join(
            f"\\newcommand{{\\{name}}}{{%\n{body}\n}}" for name, body in self.grid_macros.items()
        )
        return rf"""\documentclass[twoside]{{article}}
\usepackage[paperwidth={mm(w)}mm,paperheight={mm(h)}mm,left={mm(p.border)}mm,right={mm(p.border)}mm,top={mm(p.border + p.header)}mm,bottom={mm(bottom)}mm,headheight=0pt,headsep=0pt,footskip={mm(footskip)}mm]{{geometry}}
\usepackage{{fontspec}}
\usepackage{{xeCJK}}
\usepackage{{xcolor}}
\usepackage{{graphicx}}
\usepackage{{multicol}}
\usepackage{{tikz}}
{_font_command(self.font)}
\setlength{{\parindent}}{{0pt}}
\setlength{{\parskip}}{{0pt}}
\makeatletter
\def\ps@copybook{{\let\@oddhead\@empty\let\@evenhead\@empty
  \def\@oddfoot{{\hfil\small\thepage\hfil}}\let\@evenfoot\@oddfoot}}
\makeatother
\pagestyle{{{"copybook" if self.page_numbers else "empty"}}}
\tikzset{{
  cb frame/.style={{line width={s.frame_width}pt, {_ink(s.line_ink)}}},
  cb line/.style={{line width={s.line_width}pt, {_ink(s.line_ink)}}},
  cb guide/.style={{line width={s.guide_width}pt, black!{s.guide_ink:g}, dash pattern=on 1.2pt off 1.2pt}},
  cb box/.style={{line width={s.guide_width}pt, black!{s.guide_ink:g}}},
  cb glyph/.style={{inner sep=0pt, outer sep=0pt}},
}}
{grids}
{self.extra_preamble}{self.markers.tex_preamble() if self.markers is not None else ""}"""

    # -- pages -------------------------------------------------------------

    def add(self, tex: str) -> None:
        """Raw TeX; only the TeX engine can render it."""
        self.body.append(tex)

    def start_front_matter(self) -> None:
        self._has_front_matter = True
        self.body.append(FrontMatter())

    def start_main_matter(self) -> None:
        # After front matter, start page 1 on a right-hand (odd) page.
        self.body.append(MainMatter(self._has_front_matter))

    def add_index(self, index: IndexBlock) -> None:
        self.body.append(index)

    def overlay_page(self, commands: list, header: RunningHead | str | None = None, record: dict | None = None) -> None:
        """One page drawn entirely from absolutely positioned display items.

        ``record`` (grid area and cells) goes into the geometry sidecar.
        """
        if record is not None:
            self.grid_pages.append(record)
        self.body.append(Page(list(commands), header or None, record))

    def cover_page(self, commands: list) -> None:
        """An unnumbered first page; page numbering restarts after it."""
        self.has_cover = True
        self.body.append(Page(list(commands), cover=True))

    @property
    def pages(self) -> list[Page]:
        return [part for part in self.body if isinstance(part, Page)]

    # -- TeX ---------------------------------------------------------------

    def _header_tex(self, header) -> str:
        if isinstance(header, RunningHead):
            if header.last is None:
                return escape(header.first)
            # A TeX en dash: a Unicode "–" would be typeset by the CJK font.
            return f"{escape(header.first)}\\enspace--\\enspace{{}}{escape(header.last)}"
        return header or ""

    def _page_tex(self, part: Page) -> str:
        w, _ = self.page.size
        parts = [
            r"\null",
            r"\begin{tikzpicture}[remember picture,overlay]",
            r"\begin{scope}[shift={(current page.north west)},x=1mm,y=-1mm]",
        ]
        header = self._header_tex(part.header)
        if header and self.page.header > 0:
            size = self.page.header * 0.5
            y = self.page.border + self.page.header / 2
            if self.markers is not None:  # between the top markers, at their height
                size, y = min(size, 4.0), self.markers.header_y
            parts.append(
                f"\\node[cb glyph, font=\\fontsize{{{mm(size)}mm}}{{{mm(size * 1.2)}mm}}\\selectfont] "
                f"at ({mm(w / 2)},{mm(y)}) {{{header}}};"
            )
        parts += [item_tex(item, self) for item in part.items]
        parts += [r"\end{scope}", r"\end{tikzpicture}", r"\clearpage"]
        tex = "\n".join(parts)
        if part.cover:
            return "\n".join([r"\thispagestyle{empty}", tex, r"\pagenumbering{arabic}"])
        return tex

    def _part_tex(self, part) -> str:
        if isinstance(part, str):
            return part
        if isinstance(part, Page):
            return self._page_tex(part)
        if isinstance(part, FrontMatter):
            return r"\pagenumbering{roman}"
        if isinstance(part, MainMatter):
            clear = r"\cleardoublepage" if part.after_front_matter else r"\clearpage"
            return clear + r"\pagenumbering{arabic}"
        if isinstance(part, IndexBlock):
            return index_tex(part)
        raise TypeError(f"Cannot render {part!r} as TeX")

    def render(self) -> str:
        body = [self._part_tex(part) for part in self.body]
        return "\n".join([self.preamble(), r"\begin{document}", *body, r"\end{document}", ""])


# ---------------------------------------------------------------------------
# Display items as TikZ
# ---------------------------------------------------------------------------

# Ideographic em box of the CJK font relative to the baseline (KaiTi: ascent
# 220/256, descent 36/256; most CJK fonts are close to 0.88/0.12). Giving the
# node exactly that box centres the em square on the anchor. Absolute lengths
# are required: "em" in TikZ's text height refers to the surrounding font.
FONT_ASCENT = 0.86
FONT_DESCENT = 0.14


def _len(value: float, fmt: str) -> str:
    return mm(value) if fmt == "fixed" else f"{value:g}"


def item_tex(item, doc: Document) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, GridDrawing):
        return f"\\{item.name}"
    if isinstance(item, StrokeGlyph):
        path = doc.painter.cache.glyph_file(item)
        return f"\\node[cb glyph] at ({mm(item.cx)},{mm(item.cy)}) {{{doc.painter.include(path, f'width={mm(item.size)}mm')}}};"
    if isinstance(item, FontGlyph):
        size, ink = item.size, item.ink
        colour = "" if ink >= 100 else f", text=black!{ink:g}"
        return (
            f"\\node[cb glyph, font=\\fontsize{{{mm(size)}mm}}{{{mm(size)}mm}}\\selectfont, "
            f"text height={mm(size * FONT_ASCENT)}mm, text depth={mm(size * FONT_DESCENT)}mm{colour}] "
            f"at ({mm(item.cx)},{mm(item.cy)}) {{{escape(item.char)}}};"
        )
    if isinstance(item, TextLine):
        return (
            f"\\node[cb glyph, font=\\fontsize{{{_len(item.size, item.fmt)}mm}}{{{_len(item.leading, item.fmt)}mm}}\\selectfont] "
            f"at ({mm(item.x)},{_len(item.y, item.fmt)}) {{{escape(item.text)}}};"
        )
    if isinstance(item, QRCode):
        from copybook.markers import qr_tikz

        return qr_tikz(item.payload, item.x, item.y, item.size)
    if isinstance(item, RowLabel):
        label = escape(item.readings)
        if item.stroke_count:
            label += f"\\enspace{{\\color{{black!60}}{item.stroke_count}画}}"
        if item.strip is not None:
            s = item.strip
            path = doc.painter.cache.stroke_order(s.char, s.strokes)
            label += "\\quad" + doc.painter.include(
                path, f"height={mm(s.height)}mm,width={mm(s.max_width)}mm,keepaspectratio"
            )
        size = mm(item.size)
        return (
            f"\\node[cb glyph, anchor=base west, font=\\fontsize{{{size}mm}}{{{size}mm}}\\selectfont] "
            f"at ({mm(item.x)},{mm(item.baseline)}) {{{label}}};"
        )
    raise TypeError(f"Cannot render {item!r} as TeX")


INDEX_PREAMBLE = r"""
\newcommand{\cbindexletter}[1]{\par\addvspace{1.4ex}{\large\bfseries #1}\par\nobreak\addvspace{0.3ex}}
\newcommand{\cbindexentry}[3]{\par\hangindent=1.5em\hangafter=1\noindent
  #1\enspace{}#2\nobreak\dotfill\nobreak#3}
"""


def index_tex(index: IndexBlock) -> str:
    out = [
        r"\begin{center}{\fontsize{6mm}{7mm}\selectfont " + escape(index.title) + r"}\end{center}",
        r"\vspace{1mm}",
        r"{\fontsize{3.3mm}{4.3mm}\selectfont",
        r"\setlength{\columnsep}{5mm}",
        f"\\begin{{multicols}}{{{index.columns}}}",
        r"\raggedcolumns",
    ]
    for letter, entries in index.groups:
        out.append(f"\\cbindexletter{{{escape(letter)}}}")
        for e in entries:
            out.append(f"\\cbindexentry{{{escape(e.reading)}}}{{{escape(e.chars)}}}{{{e.page}}}")
    out += [r"\end{multicols}", "}", r"\clearpage"]
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Compilation
# ---------------------------------------------------------------------------


def compile_pdf(
    tex: str, build_dir: Path, output: Path, passes: int = 2, files: dict[str, str] | None = None
) -> Path:
    """Write ``main.tex`` into ``build_dir``, run XeLaTeX and copy the PDF to ``output``.

    Two passes are needed: TikZ overlays learn their position on the page
    from the ``.aux`` file written by the first pass.
    """
    if shutil.which("xelatex") is None:
        raise CopybookError("xelatex not found. Install TeX Live, MiKTeX or MacTeX.")

    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    (build_dir / "main.tex").write_text(tex, encoding="utf-8")
    for name, content in (files or {}).items():
        (build_dir / name).write_text(content, encoding="utf-8")
    pdf = build_dir / "main.pdf"
    pdf.unlink(missing_ok=True)

    for _ in range(passes):
        proc = subprocess.run(
            ["xelatex", "-interaction=nonstopmode", "-halt-on-error", "main.tex"],
            cwd=build_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            log = build_dir / "main.log"
            text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else proc.stdout
            start = text.find("\n!")  # TeX error messages start with "!"
            excerpt = "\n".join(text[start:].splitlines()[:12]) if start >= 0 else text[-3000:]
            raise CopybookError(f"XeLaTeX failed (full log: {log}):\n{excerpt.strip()}")

    if not pdf.is_file():
        raise CopybookError("XeLaTeX finished but produced no PDF")

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(pdf, output)
    return output
