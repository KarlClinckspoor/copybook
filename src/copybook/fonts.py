"""Fonts for the direct PDF engine: metrics, outlines and the bit of text shaping it needs.

Text is drawn as glyph outlines (no font embedding), so the output looks the
same in every viewer and a user's own font never leaves their machine as a
file. What XeLaTeX does with text is copied closely enough for page numbers,
running heads, the cover, rows labels and the index:

* Latin text uses Latin Modern Roman in the optical size fontspec picks
  (the OpenType ``size`` feature ranges), with pair kerning.
* CJK characters use the CJK font; spaces next to them follow xeCJK.
* ``--`` is an en dash, as with TeX ligatures.
"""

from __future__ import annotations

import bisect
import io
import os
import sys
import unicodedata
import zlib
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from pathlib import Path

from copybook import CopybookError

PT = 72.0 / 72.27  # TeX point -> PDF point
MM = 72.0 / 25.4  # millimetre -> PDF point


def _num(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


# ---------------------------------------------------------------------------
# One font file
# ---------------------------------------------------------------------------


class Font:
    """A TrueType or OpenType (CFF) font read with fontTools."""

    def __init__(self, source: str | Path | bytes, number: int = 0, name: str = ""):
        from fontTools.ttLib import TTFont

        file = io.BytesIO(source) if isinstance(source, bytes) else str(source)
        try:
            self.tt = TTFont(file, fontNumber=number, lazy=True)
        except Exception as exc:  # noqa: BLE001 - any parse failure means "not a usable font"
            raise CopybookError(f"Cannot read font {name or source}: {exc}") from None
        self.name = name or (str(source) if not isinstance(source, bytes) else "font")
        self.upem = self.tt["head"].unitsPerEm
        self.cmap = self.tt.getBestCmap() or {}
        self.glyphset = self.tt.getGlyphSet()
        self.hmtx = self.tt["hmtx"]
        self._bounds: dict[str, tuple | None] = {}
        self._outline: dict[str, str] = {}
        self._kern_cache: dict[tuple[str, str], int] = {}
        self._kern_tables = None

    def glyph(self, ch: str) -> str | None:
        return self.cmap.get(ord(ch))

    def has(self, ch: str) -> bool:
        return ord(ch) in self.cmap

    def advance(self, glyph: str) -> int:
        return self.hmtx[glyph][0]

    def bounds(self, glyph: str) -> tuple[float, float, float, float] | None:
        """Ink box (xMin, yMin, xMax, yMax) in font units, None for blank glyphs."""
        if glyph not in self._bounds:
            # The control-point box, as XeTeX measures glyph height and depth.
            from fontTools.pens.boundsPen import ControlBoundsPen

            pen = ControlBoundsPen(self.glyphset)
            self.glyphset[glyph].draw(pen)
            self._bounds[glyph] = pen.bounds
        return self._bounds[glyph]

    def outline(self, glyph: str) -> str:
        """PDF path operators for the glyph, in font units."""
        if glyph not in self._outline:
            pen = _PdfPen(self.glyphset)
            self.glyphset[glyph].draw(pen)
            self._outline[glyph] = "\n".join(pen.ops)
        return self._outline[glyph]

    def kerning(self, left: str, right: str) -> int:
        """Horizontal adjustment from the GPOS ``kern`` feature (pair positioning)."""
        key = (left, right)
        if key not in self._kern_cache:
            self._kern_cache[key] = self._lookup_kerning(left, right)
        return self._kern_cache[key]

    def _pair_tables(self) -> list:
        if self._kern_tables is None:
            self._kern_tables = []
            if "GPOS" in self.tt:
                table = self.tt["GPOS"].table
                indices = sorted(
                    {i for fr in table.FeatureList.FeatureRecord if fr.FeatureTag == "kern" for i in fr.Feature.LookupListIndex}
                )
                for i in indices:
                    lookup = table.LookupList.Lookup[i]
                    subtables = []
                    for st in lookup.SubTable:
                        if lookup.LookupType == 9:
                            st = st.ExtSubTable
                        if getattr(st, "LookupType", 2) == 2 and hasattr(st, "Coverage"):
                            subtables.append((st, {g: n for n, g in enumerate(st.Coverage.glyphs)}))
                    self._kern_tables.append(subtables)
        return self._kern_tables

    def _lookup_kerning(self, left: str, right: str) -> int:
        total = 0
        for subtables in self._pair_tables():
            for st, coverage in subtables:
                index = coverage.get(left)
                if index is None:
                    continue
                if st.Format == 1:
                    record = next((r for r in st.PairSet[index].PairValueRecord if r.SecondGlyph == right), None)
                    if record is None:
                        continue
                    value = record.Value1
                else:
                    c1 = st.ClassDef1.classDefs.get(left, 0)
                    c2 = st.ClassDef2.classDefs.get(right, 0)
                    value = st.Class1Record[c1].Class2Record[c2].Value1
                total += getattr(value, "XAdvance", 0) or 0 if value is not None else 0
                break  # the first subtable that applies ends the lookup
        return total


class _PdfPen:
    """fontTools pen writing PDF path operators (quadratic curves become cubics)."""

    def __new__(cls, glyphset):
        from fontTools.pens.basePen import BasePen

        class Pen(BasePen):
            def __init__(self, gs):
                super().__init__(gs)
                self.ops: list[str] = []

            def _moveTo(self, p):
                self.ops.append(f"{_num(p[0])} {_num(p[1])} m")

            def _lineTo(self, p):
                self.ops.append(f"{_num(p[0])} {_num(p[1])} l")

            def _curveToOne(self, p1, p2, p3):
                self.ops.append(" ".join(_num(v) for v in (*p1, *p2, *p3)) + " c")

            def _closePath(self):
                self.ops.append("h")

            def _endPath(self):
                pass

        return Pen(glyphset)


# ---------------------------------------------------------------------------
# Latin Modern, the default text font of the TeX engine
# ---------------------------------------------------------------------------

# Optical sizes as XeLaTeX picks them from the fonts' ``size`` feature:
# (file, largest size in TeX points that uses it).
_LM_REGULAR = (
    ("lmroman5-regular.otf", 5.5),
    ("lmroman6-regular.otf", 6.5),
    ("lmroman7-regular.otf", 7.5),
    ("lmroman8-regular.otf", 8.5),
    ("lmroman9-regular.otf", 9.5),
    ("lmroman10-regular.otf", 11.0),
    ("lmroman12-regular.otf", 14.0),
    ("lmroman17-regular.otf", float("inf")),
)
LM_BOLD_12 = "lmroman12-bold.otf"  # \large\bfseries, the index letters


def latin_modern_file(name: str) -> bytes:
    return resources.files("copybook").joinpath("latinmodern", name).read_bytes()


@cache
def latin_modern(name: str) -> Font:
    return Font(latin_modern_file(name), name=name)


def latin_modern_for(size_pt: float) -> Font:
    """The optical size of Latin Modern Roman that XeLaTeX uses at ``size_pt`` TeX points."""
    for name, upto in _LM_REGULAR:
        if size_pt <= upto + 1e-6:
            return latin_modern(name)
    raise AssertionError("unreachable")


# ---------------------------------------------------------------------------
# Finding the CJK font
# ---------------------------------------------------------------------------

_KNOWN_FILES = {
    # Font names people pass to the TeX engine, and the files that usually provide them.
    "kaiti": ("simkai.ttf", "STKAITI.TTF", "Kaiti.ttc"),
    "simkai": ("simkai.ttf",),
    "stkaiti": ("STKAITI.TTF",),
    "songti": ("simsun.ttc", "Songti.ttc"),
    "simsun": ("simsun.ttc",),
    "fangsong": ("simfang.ttf",),
    "simhei": ("simhei.ttf",),
    "lxgw wenkai": ("LXGWWenKai-Regular.ttf",),
    "ar pl ukai cn": ("ukai.ttc",),
}


def _font_dirs() -> list[Path]:
    dirs = []
    if sys.platform == "win32":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(Path(windir) / "Fonts")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    elif sys.platform == "darwin":
        dirs += [Path("/System/Library/Fonts"), Path("/System/Library/Fonts/Supplemental"), Path("/Library/Fonts"),
                 Path.home() / "Library" / "Fonts"]
    else:
        dirs += [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".local/share/fonts",
                 Path.home() / ".fonts"]
    return [d for d in dirs if d.is_dir()]


def _family_names(path: Path) -> list[tuple[int, set[str]]]:
    """(font number, lower-case family and full names) for every font in a file."""
    from fontTools.ttLib import TTCollection, TTFont

    try:
        if path.suffix.lower() == ".ttc":
            fonts = list(TTCollection(str(path), lazy=True).fonts)
        else:
            fonts = [TTFont(str(path), lazy=True)]
    except Exception:  # noqa: BLE001 - unreadable files are skipped
        return []
    out = []
    for number, tt in enumerate(fonts):
        names = {str(rec.toUnicode()).lower() for rec in tt["name"].names if rec.nameID in (1, 4, 16)}
        out.append((number, names))
    return out


@dataclass(frozen=True)
class FontRef:
    path: Path
    number: int = 0


def find_font(font: str) -> FontRef:
    """A font file path, or an installed font name, as a file the PDF engine can read."""
    path = Path(font)
    if path.suffix.lower() in {".ttf", ".otf", ".ttc"}:
        if not path.is_file():
            raise CopybookError(f"Font file not found: {font}")
        return FontRef(path)
    wanted = font.strip().lower()
    dirs = _font_dirs()
    for filename in _KNOWN_FILES.get(wanted, ()):
        for d in dirs:
            for candidate in (d / filename, *d.rglob(filename)):
                if candidate.is_file():
                    for number, names in _family_names(candidate):
                        if wanted in names or len(_family_names(candidate)) == 1:
                            return FontRef(candidate, number)
    for d in dirs:
        for candidate in d.rglob("*"):
            if candidate.suffix.lower() in {".ttf", ".otf", ".ttc"}:
                for number, names in _family_names(candidate):
                    if wanted in names:
                        return FontRef(candidate, number)
    raise CopybookError(
        f"Font {font!r} not found. Pass a .ttf/.otf/.ttc file with --font, for example "
        "LXGW WenKai (https://github.com/lxgw/LxgwWenKai)."
    )


# ---------------------------------------------------------------------------
# Fonts split into pieces, and fonts registered by name (the web app)
# ---------------------------------------------------------------------------


class FontPieces:
    """A big CJK font cut by code point into small fonts, loaded only when a character needs one.

    ``index`` is the ``index.json`` written by ``tools/build_web.py``: the
    ranges of code points each piece covers. ``load(name)`` returns a piece's
    bytes (zlib-compressed TrueType); in the browser it fetches the file.
    Every piece keeps the font's units per em, metrics and ``.notdef``, so a
    page may draw from several pieces as if from one font.
    """

    def __init__(self, index: dict, load, name: str = ""):
        self.name = name or index.get("name", "font")
        self.ranges = [(first, last, file) for first, last, file in index["pieces"]]
        self._starts = [first for first, _, _ in self.ranges]
        self._load = load
        self._fonts: dict[str, Font] = {}

    def _piece(self, file: str) -> Font:
        font = self._fonts.get(file)
        if font is None:
            data = self._load(file)
            if data[:2] == b"\x78\xda" or file.endswith(".z"):
                data = zlib.decompress(data)
            font = self._fonts[file] = Font(data, name=f"{self.name}/{file}")
        return font

    def font_for(self, ch: str) -> Font | None:
        cp = ord(ch)
        i = bisect.bisect_right(self._starts, cp) - 1
        if i < 0 or cp > self.ranges[i][1]:
            return None
        font = self._piece(self.ranges[i][2])
        return font if font.glyph(ch) is not None else None

    def notdef_font(self) -> Font:
        return self._piece(self.ranges[0][2])


_REGISTERED: dict[str, object] = {}


def register_font(name: str, source) -> None:
    """Make ``source`` (a :class:`Font`, :class:`FontPieces` or a function returning one) the font called ``name``."""
    _REGISTERED[name.strip().lower()] = source


def cjk_source(name: str):
    """What the PDF engine draws Chinese text with: a registered font, or a font file found by name.

    The file is opened only when a page needs a Chinese character.
    """
    registered = _REGISTERED.get(name.strip().lower())
    if registered is not None:
        return registered

    def load() -> Font:
        ref = find_font(name)
        return Font(ref.path, ref.number, name=name)

    return load


# ---------------------------------------------------------------------------
# Text shaping
# ---------------------------------------------------------------------------


def is_cjk(ch: str) -> bool:
    """Characters xeCJK sets in the CJK font (ideographs, CJK punctuation, the middle dot)."""
    cp = ord(ch)
    return (
        cp == 0x00B7
        or 0x2E80 <= cp <= 0x9FFF
        or 0xF900 <= cp <= 0xFAFF
        or 0xFE30 <= cp <= 0xFE4F
        or 0xFF00 <= cp <= 0xFFEF
        or 0x20000 <= cp <= 0x3FFFF
    )


def _is_ideograph(ch: str) -> bool:
    return is_cjk(ch) and unicodedata.category(ch).startswith("L")


@dataclass
class PlacedGlyph:
    font: Font
    glyph: str
    x: float  # pt from the start of the line
    size: float  # pt
    ink: float = 100.0
    dy: float = 0.0  # raise, pt (combining marks)


@dataclass
class Line:
    glyphs: list[PlacedGlyph] = field(default_factory=list)
    width: float = 0.0  # pt

    def extend(self, other: Line, gap: float = 0.0) -> None:
        start = self.width + gap
        for g in other.glyphs:
            g.x += start
        self.glyphs += other.glyphs
        self.width = start + other.width

    @property
    def height(self) -> float:
        """XeTeX box height: the tallest glyph's ink top above the baseline (pt)."""
        return max((g.font.bounds(g.glyph)[3] * g.size / g.font.upem + g.dy
                    for g in self.glyphs if g.font.bounds(g.glyph)), default=0.0)

    @property
    def depth(self) -> float:
        return max((-g.font.bounds(g.glyph)[1] * g.size / g.font.upem - g.dy
                    for g in self.glyphs if g.font.bounds(g.glyph)), default=0.0)


class TextShaper:
    """Lays out one line of mixed Latin / CJK text at a given size."""

    def __init__(self, cjk):
        """``cjk``: a :class:`Font`, a :class:`FontPieces`, or a function returning one (called when first needed)."""
        self._cjk_source = cjk
        self.missing: set[str] = set()  # characters the CJK font does not have

    @property
    def cjk(self):
        if callable(self._cjk_source) and not isinstance(self._cjk_source, (Font, FontPieces)):
            self._cjk_source = self._cjk_source()
        return self._cjk_source

    def cjk_glyph(self, ch: str) -> tuple[Font, str] | None:
        """The font and glyph that draw ``ch``, or None when the CJK font lacks it."""
        src = self.cjk
        font = src.font_for(ch) if isinstance(src, FontPieces) else src
        if font is None:
            return None
        glyph = font.glyph(ch)
        return (font, glyph) if glyph is not None else None

    def notdef(self) -> tuple[Font, str]:
        src = self.cjk
        font = src.notdef_font() if isinstance(src, FontPieces) else src
        return font, font.tt.getGlyphOrder()[0]

    def latin_word(self, text: str, size: float, font: Font | None = None, ink: float = 100.0) -> Line:
        font = font or latin_modern_for(size)
        text = text.replace("--", "\u2013")
        line = Line()
        x = 0.0
        prev = None
        scale = size / font.upem
        for ch in text:
            glyph = font.glyph(ch)
            if glyph is None:
                decomposed = unicodedata.normalize("NFD", ch)
                base, marks = decomposed[0], decomposed[1:]
                glyph = font.glyph(base)
                if glyph is None:
                    found = self.cjk_glyph(ch)
                    if found is not None:
                        cf, cg = found
                        line.glyphs.append(PlacedGlyph(cf, cg, x, size, ink))
                        x += cf.advance(cg) * size / cf.upem
                    prev = None
                    continue
                if prev is not None:
                    x += font.kerning(prev, glyph) * scale
                advance = font.advance(glyph) * scale
                line.glyphs.append(PlacedGlyph(font, glyph, x, size, ink))
                bounds = font.bounds(glyph)
                for mark in marks:
                    mg = self._mark_glyph(font, mark)
                    if mg is None:
                        continue
                    mb = font.bounds(mg)
                    if bounds and mb:
                        mx = x + ((bounds[0] + bounds[2]) - (mb[0] + mb[2])) / 2 * scale
                        dy = max(0.0, (bounds[3] - font.bounds(font.glyph("x") or glyph)[3])) * scale if font.glyph("x") else 0
                        line.glyphs.append(PlacedGlyph(font, mg, mx, size, ink, dy))
                x += advance
                prev = glyph
                continue
            if prev is not None:
                x += font.kerning(prev, glyph) * scale
            line.glyphs.append(PlacedGlyph(font, glyph, x, size, ink))
            x += font.advance(glyph) * scale
            prev = glyph
        line.width = x
        return line

    @staticmethod
    def _mark_glyph(font: Font, mark: str) -> str | None:
        # Spacing accents sit at the right height for lower-case letters.
        spacing = {"\u0304": "\u00af", "\u0301": "\u00b4", "\u030c": "\u02c7", "\u0300": "`", "\u0308": "\u00a8"}
        return font.glyph(mark) or font.glyph(spacing.get(mark, mark))

    def cjk_char(self, ch: str, size: float, ink: float = 100.0) -> Line:
        found = self.cjk_glyph(ch)
        if found is None:  # like XeTeX: the font's .notdef box ("Missing character" in its log)
            self.missing.add(ch)
            found = self.notdef()
        font, glyph = found
        return Line([PlacedGlyph(font, glyph, 0.0, size, ink)], font.advance(glyph) * size / font.upem)

    def space(self, size: float) -> float:
        font = latin_modern_for(size)
        glyph = font.glyph(" ")
        return font.advance(glyph) * size / font.upem

    def ecglue(self, size: float) -> float:
        """xeCJK's glue between an ideograph and Latin text: an interword space (``CJKecglue = ~``)."""
        return self.space(size)

    def line(self, text: str, size: float, ink: float = 100.0) -> Line:
        """Shape mixed text: runs of Latin, CJK characters, spaces handled like xeCJK."""
        out = Line()
        pending_space = False
        prev_kind = None  # "latin", "ideo", "punct"
        i = 0
        while i < len(text):
            ch = text[i]
            if ch.isspace():
                pending_space = True
                i += 1
                continue
            if is_cjk(ch):
                kind = "ideo" if _is_ideograph(ch) else "punct"
                gap = 0.0
                if prev_kind == "latin":
                    if pending_space:
                        gap = self.space(size)
                    elif kind == "ideo":
                        gap = self.ecglue(size)
                out.extend(self.cjk_char(ch, size, ink), gap)
                prev_kind = kind
                pending_space = False
                i += 1
                continue
            j = i
            while j < len(text) and not text[j].isspace() and not is_cjk(text[j]):
                j += 1
            gap = 0.0
            if prev_kind == "latin" and pending_space:
                gap = self.space(size)
            elif prev_kind == "ideo":
                gap = self.ecglue(size)
            out.extend(self.latin_word(text[i:j], size, ink=ink), gap)
            prev_kind = "latin"
            pending_space = False
            i = j
        return out
