"""The direct PDF engine: draws a :class:`copybook.tex.Document` without TeX.

It follows what the XeLaTeX engine produces closely: the same coordinates
(rounded the way the TeX writer rounds them), line widths in TeX points,
the same page sequence (cover, roman-numbered index, blank page before the
body when needed), page numbers in Latin Modern and markers on every page.
Grid and glyph pages match the TeX output to within a pixel at 300 dpi;
text (index, running heads, cover) is close but not identical.

The output is deterministic: no dates, no random IDs, objects in a fixed order.
Everything here is pure Python so it also runs in the browser (Pyodide).
"""

from __future__ import annotations

import hashlib
import zlib
from dataclasses import dataclass

import segno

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
from copybook.fonts import MM, PT, Font, Line, TextShaper, latin_modern_for
from copybook.geometry import grid_shapes
from copybook.glyphs import EM, PDF_SCALE, glyph_content, stroke_order_content
from copybook.markers import MODULES, SLOTS, patterns
from copybook.tex import FONT_ASCENT, FONT_DESCENT, Document, mm

TEX_MM = 72.27 / 25.4  # TeX points per millimetre


def _n(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _s(v: float) -> str:
    """A scale factor: enough digits that a 0.01 pt glyph scale keeps its size."""
    return f"{v:.8f}".rstrip("0").rstrip(".")


def _r(v: float) -> float:
    """A length as the TeX writer prints it (two decimals)."""
    return float(mm(v))


def _gray(ink: float) -> str:
    return _n(1 - ink / 100)


def roman(n: int) -> str:
    out = []
    for value, digits in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"),
                          (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= value:
            out.append(digits)
            n -= value
    return "".join(out)


# ---------------------------------------------------------------------------
# PDF objects
# ---------------------------------------------------------------------------


class _Writer:
    def __init__(self):
        self.objects: list[bytes | None] = []

    def reserve(self) -> int:
        self.objects.append(None)
        return len(self.objects)

    def set(self, number: int, body: bytes | str) -> None:
        self.objects[number - 1] = body.encode("latin-1") if isinstance(body, str) else body

    def add(self, body: bytes | str) -> int:
        number = self.reserve()
        self.set(number, body)
        return number

    def stream(self, content: str, extra: str = "") -> bytes:
        data = zlib.compress(content.encode("ascii"), 9)
        return f"<< {extra}/Length {len(data)} /Filter /FlateDecode >>\nstream\n".encode() + data + b"\nendstream"

    def output(self, root: int) -> bytes:
        out = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for number, body in enumerate(self.objects, start=1):
            assert body is not None, f"object {number} never written"
            offsets.append(len(out))
            out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(self.objects) + 1}\n0000000000 65535 f \n".encode()
        out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
        out += f"trailer\n<< /Size {len(self.objects) + 1} /Root {root} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        return bytes(out)


class _Forms:
    """Form XObjects shared by all pages: stroke glyphs and text glyph outlines."""

    def __init__(self, writer: _Writer):
        self.writer = writer
        self.names: dict[str, str] = {}  # key -> resource name
        self.refs: dict[str, int] = {}  # resource name -> object number
        self.font_ids: dict[int, int] = {}
        self._fonts: list = []  # keeps fonts alive so their ids stay unique

    def form(self, key: str, bbox: tuple, content: str, prefix: str) -> str:
        name = self.names.get(key)
        if name is None:
            name = f"{prefix}{len(self.names)}"
            box = " ".join(_n(v) for v in bbox)
            self.refs[name] = self.writer.add(
                self.writer.stream(content, f"/Type /XObject /Subtype /Form /BBox [{box}] ")
            )
            self.names[key] = name
        return name

    def strokes(self, content: str, width: float = EM) -> str:
        """A stroke drawing in source units, scaled to PDF points like the TeX engine's glyph files."""
        body = f"{PDF_SCALE} 0 0 {PDF_SCALE} 0 0 cm\n{content}"
        key = "s" + hashlib.sha1(f"{width}\n{body}".encode()).hexdigest()
        return self.form(key, (0, 0, width * PDF_SCALE, EM * PDF_SCALE), body, "S")

    def glyph(self, font: Font, glyph: str) -> str | None:
        bounds = font.bounds(glyph)
        if bounds is None:
            return None
        if id(font) not in self.font_ids:
            self.font_ids[id(font)] = len(self.font_ids)
            self._fonts.append(font)
        fid = self.font_ids[id(font)]
        return self.form(f"g{fid}/{glyph}", bounds, font.outline(glyph) + "\nf", "G")

    def resources(self) -> int:
        entries = " ".join(f"/{name} {ref} 0 R" for name, ref in self.refs.items())
        return self.writer.add(f"<< /ProcSet [/PDF] /XObject << {entries} >> >>")


# ---------------------------------------------------------------------------
# Drawing one page
# ---------------------------------------------------------------------------


@dataclass
class _Sheet:
    """A physical page to draw: display items plus TeX's page furniture."""

    items: list
    header: object = None
    folio: str | None = None  # page number shown in the footer
    index_lines: list | None = None  # typeset index lines (see textlayout)


class _Painter:
    def __init__(self, doc: Document, forms: _Forms, shaper: TextShaper):
        self.doc = doc
        self.forms = forms
        self.shaper = shaper
        w, h = doc.page.size
        self.width = _r(w)
        self.height = _r(h)
        self.W = self.width * MM
        self.H = self.height * MM
        self.ops: list[str] = []

    # -- coordinates ---------------------------------------------------------

    def X(self, x_mm: float) -> float:
        return x_mm * MM

    def Y(self, y_mm: float) -> float:
        return self.H - y_mm * MM

    # -- primitives ------------------------------------------------------------

    def rect_fill(self, gray: str, rects: list[tuple[float, float, float, float]]) -> None:
        """Filled rectangles given as PDF-space corners (x1, y1, x2, y2), drawn like TikZ."""
        self.ops.append(f"{gray} g")
        for x1, y1, x2, y2 in rects:
            self.ops.append(f"{_n(x1)} {_n(y1)} m {_n(x1)} {_n(y2)} l {_n(x2)} {_n(y2)} l {_n(x2)} {_n(y1)} l h")
        self.ops.append("f")

    def place_form(self, name: str, a: float, d: float, e: float, f: float) -> None:
        self.ops.append(f"q {_s(a)} 0 0 {_s(d)} {_n(e)} {_n(f)} cm /{name} Do Q")

    def text(self, line: Line, x_pt: float, baseline_pt: float) -> None:
        """Draw a shaped line; x and baseline in PDF points (y up). Sizes in the line are TeX points."""
        ink = None
        for g in line.glyphs:
            name = self.forms.glyph(g.font, g.glyph)
            if name is None:
                continue
            if g.ink != ink:
                self.ops.append(f"{_gray(g.ink)} g")
                ink = g.ink
            s = g.size * PT / g.font.upem
            self.place_form(name, s, s, x_pt + g.x * PT, baseline_pt + g.dy * PT)

    def centred_text(self, line: Line, cx_mm: float, cy_mm: float) -> None:
        """A TikZ node with inner sep 0 centred on (cx, cy): the box is the line's ink height."""
        h, d = line.height, line.depth
        self.text(line, self.X(cx_mm) - line.width * PT / 2, self.Y(cy_mm) - (h - d) / 2 * PT)

    # -- display items ---------------------------------------------------------

    def grid(self, item: GridDrawing) -> None:
        style = self.doc.style
        shapes = grid_shapes(self.doc.grids[item.name], style)
        for items, width, ink, dashed in (
            (shapes.guides, style.guide_width, style.guide_ink, True),
            (shapes.boxes, style.guide_width, style.guide_ink, False),
            (shapes.lines, style.line_width, style.line_ink, False),
            (shapes.frame, style.frame_width, style.line_ink, False),
        ):
            if not items:
                continue
            # TikZ: "black" for full ink, black!ink otherwise; the guide style always uses black!ink.
            self.ops.append(f"{_n(width * PT)} w {_gray(ink)} G")
            self.ops.append(f"[{_s(1.2 * PT)} {_s(1.2 * PT)}] 0 d" if dashed else "[] 0 d")
            for kind, x1, y1, x2, y2 in items:
                X1, Y1, X2, Y2 = self.X(_r(x1)), self.Y(_r(y1)), self.X(_r(x2)), self.Y(_r(y2))
                if kind == "line":
                    self.ops.append(f"{_n(X1)} {_n(Y1)} m {_n(X2)} {_n(Y2)} l")
                else:
                    self.ops.append(f"{_n(X1)} {_n(Y1)} m {_n(X1)} {_n(Y2)} l {_n(X2)} {_n(Y2)} l {_n(X2)} {_n(Y1)} l h")
            self.ops.append("S")
        self.ops.append("[] 0 d")

    def stroke_glyph(self, item: StrokeGlyph) -> None:
        name = self.forms.strokes(glyph_content(item.strokes, item.align, list(item.inks), item.colours, item.numbers))
        size = _r(item.size) * MM
        s = size / (EM * PDF_SCALE)
        self.place_form(name, s, s, self.X(_r(item.cx)) - size / 2, self.Y(_r(item.cy)) - size / 2)

    def font_glyph(self, item: FontGlyph) -> None:
        size_pt = _r(item.size) * TEX_MM
        line = self.shaper.cjk_char(item.char, size_pt, item.ink)
        h, d = _r(item.size * FONT_ASCENT), _r(item.size * FONT_DESCENT)  # explicit node box, mm
        baseline = self.Y(_r(item.cy) + (h - d) / 2)
        self.text(line, self.X(_r(item.cx)) - line.width * PT / 2, baseline)

    def text_line(self, item: TextLine) -> None:
        size = item.size if item.fmt == "g" else _r(item.size)
        y = item.y if item.fmt == "g" else _r(item.y)
        line = self.shaper.line(item.text, size * TEX_MM)
        self.centred_text(line, _r(item.x), y)

    def qr(self, item: QRCode) -> None:
        matrix = segno.make(item.payload, error="m").matrix
        module = item.size / len(matrix)
        x, y = item.x, item.y
        margin = 4 * module
        self.rect_fill("1", [(self.X(_r(x - margin)), self.Y(_r(y - margin)),
                              self.X(_r(x + item.size + margin)), self.Y(_r(y + item.size + margin)))])
        rects = []
        for r, row in enumerate(matrix):
            c = 0
            while c < len(row):
                if row[c]:
                    start = c
                    while c < len(row) and row[c]:
                        c += 1
                    rects.append((self.X(_r(x + start * module)), self.Y(_r(y + r * module)),
                                  self.X(_r(x + c * module)), self.Y(_r(y + (r + 1) * module))))
                else:
                    c += 1
        self.rect_fill("0", rects)

    def row_label(self, item: RowLabel) -> None:
        size_pt = _r(item.size) * TEX_MM
        sh = self.shaper
        line = sh.line(item.readings, size_pt)
        if item.stroke_count:
            line.extend(sh.line(f"{item.stroke_count}画", size_pt, ink=60), size_pt / 2)  # \enspace
        x0 = self.X(_r(item.x))
        baseline = self.Y(_r(item.baseline))
        self.text(line, x0, baseline)
        if item.strip is not None:
            s = item.strip
            width_units, content = stroke_order_content(s.strokes, s.align)
            name = self.forms.strokes(content, width_units)
            natural_w, natural_h = width_units * PDF_SCALE, EM * PDF_SCALE
            scale = min(_r(s.height) * MM / natural_h, _r(s.max_width) * MM / natural_w)
            x = x0 + (line.width + size_pt) * PT  # \quad
            self.place_form(name, scale, scale, x, baseline)

    def item(self, item) -> None:
        if isinstance(item, GridDrawing):
            self.grid(item)
        elif isinstance(item, StrokeGlyph):
            self.stroke_glyph(item)
        elif isinstance(item, FontGlyph):
            self.font_glyph(item)
        elif isinstance(item, TextLine):
            self.text_line(item)
        elif isinstance(item, QRCode):
            self.qr(item)
        elif isinstance(item, RowLabel):
            self.row_label(item)
        else:
            raise TypeError(f"The PDF engine cannot draw {item!r}")

    # -- page furniture ----------------------------------------------------------

    def markers(self, physical_index: int) -> None:
        layout = self.doc.markers
        s = layout.settings
        module = _r(s.size / MODULES)  # TeX: x={mm(module)}mm
        quiet = float(f"{s.quiet / (s.size / MODULES):.4f}")
        page_side = "recto" if physical_index % 2 == 0 else "verso"
        slot = physical_index % SLOTS
        bits_table = patterns()
        for box in layout.boxes(page_side):
            ox, oy = _r(box.x), _r(box.y)

            def corner(u: float, v: float) -> tuple[float, float]:
                return self.X(ox + u * module), self.Y(oy + v * module)

            def cell(u1, v1, u2, v2):
                (a, b), (c, d) = corner(u1, v1), corner(u2, v2)
                return a, b, c, d

            self.rect_fill("1", [cell(-quiet, -quiet, MODULES + quiet, MODULES + quiet)])
            self.rect_fill("0", [cell(0, 0, MODULES, MODULES)])
            bits = bits_table[4 * slot + box.corner]
            whites = [cell(1 + i % 4, 1 + i // 4, 2 + i % 4, 2 + i // 4) for i, bit in enumerate(bits) if bit == "1"]
            if whites:
                self.rect_fill("1", whites)

    def running_head(self, header) -> None:
        p = self.doc.page
        if not header or p.header <= 0:
            return
        size = p.header * 0.5
        y = p.border + p.header / 2
        if self.doc.markers is not None:
            size, y = min(size, 4.0), self.doc.markers.header_y
        size_pt = _r(size) * TEX_MM
        sh = self.shaper
        if isinstance(header, RunningHead):
            line = sh.line(header.first, size_pt)
            if header.last is not None:
                enspace = size_pt / 2
                line.extend(sh.latin_word("--", size_pt), enspace)
                line.extend(sh.line(header.last, size_pt), enspace)
        else:
            line = sh.line(str(header), size_pt)
        self.centred_text(line, _r(self.width / 2), _r(y))

    def folio(self, text: str) -> None:
        p = self.doc.page
        h = self.doc.page.size[1]
        bottom = p.border + p.footer
        footskip = max(p.footer / 2 + 1.0, 1.0)
        if self.doc.markers is not None:
            footskip = self.doc.markers.footer_y + 1.2 - (h - bottom)
        size = 9.0  # \small in a 10 pt article
        line = self.shaper.latin_word(text, size, latin_modern_for(size))
        baseline = self.Y(self.height - _r(bottom) + _r(footskip))
        left_margin = _r(p.border)
        text_width = self.width - 2 * left_margin
        x = self.X(left_margin + text_width / 2) - line.width * PT / 2
        self.text(line, x, baseline)

    def page(self, sheet: _Sheet, physical_index: int) -> str:
        self.ops = []
        if self.doc.markers is not None:
            self.markers(physical_index)
        if sheet.index_lines is not None:
            from copybook.textlayout import draw_index_lines

            draw_index_lines(self, sheet.index_lines)
        self.running_head(sheet.header)
        for item in sheet.items:
            self.item(item)
        if sheet.folio is not None:
            self.folio(sheet.folio)
        return "\n".join(self.ops)


# ---------------------------------------------------------------------------
# The page sequence
# ---------------------------------------------------------------------------


def _sheets(doc: Document, shaper: TextShaper) -> list[_Sheet]:
    """Physical pages in order, with page numbers as LaTeX would print them."""
    sheets: list[_Sheet] = []
    counter = 1
    style = "arabic"
    numbered = doc.page_numbers

    def folio() -> str | None:
        if not numbered:
            return None
        return str(counter) if style == "arabic" else roman(counter)

    for part in doc.body:
        if isinstance(part, str):
            raise TypeError("The PDF engine cannot render raw TeX")
        if isinstance(part, Page):
            if part.cover:
                sheets.append(_Sheet(part.items, part.header, None))
                counter, style = 1, "arabic"
            else:
                sheets.append(_Sheet(part.items, part.header, folio()))
                counter += 1
        elif isinstance(part, FrontMatter):
            counter, style = 1, "roman"
        elif isinstance(part, MainMatter):
            if part.after_front_matter and counter % 2 == 0:
                sheets.append(_Sheet([], None, folio()))  # \cleardoublepage
                counter += 1
            counter, style = 1, "arabic"
        elif isinstance(part, IndexBlock):
            from copybook.textlayout import layout_index

            for lines in layout_index(part, doc, shaper):
                sheets.append(_Sheet([], None, folio(), index_lines=lines))
                counter += 1
        else:
            raise TypeError(f"The PDF engine cannot render {part!r}")
    return sheets


def render_pdf(doc: Document, cjk) -> bytes:
    """The whole document as PDF bytes. ``cjk``: see :class:`copybook.fonts.TextShaper`."""
    writer = _Writer()
    forms = _Forms(writer)
    shaper = TextShaper(cjk)
    painter = _Painter(doc, forms, shaper)
    catalog = writer.reserve()
    pages_obj = writer.reserve()
    contents = []
    sheets = _sheets(doc, shaper)
    for index, sheet in enumerate(sheets):
        contents.append(painter.page(sheet, index))
    resources = forms.resources()
    width, height = round(painter.W, 2), round(painter.H, 2)
    kids = []
    for content in contents:
        stream = writer.add(writer.stream(content))
        kids.append(writer.add(
            f"<< /Type /Page /Parent {pages_obj} 0 R /MediaBox [0 0 {_n(width)} {_n(height)}] "
            f"/Resources {resources} 0 R /Contents {stream} 0 R >>"
        ))
    writer.set(pages_obj, f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>")
    writer.set(catalog, f"<< /Type /Catalog /Pages {pages_obj} 0 R >>")
    return writer.output(catalog)
