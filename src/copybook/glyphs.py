"""Vector glyphs from Make Me a Hanzi stroke outlines, written as tiny PDFs.

Make Me a Hanzi outlines live in a 1024-unit em square, y pointing up, with
the em box spanning y = -124 ... 900 (upstream renders them with
``translate(0, 900) scale(1, -1)``). The previous code flipped around 1024
instead of 900, which pushed every character 124 units - about 12% of the
cell - too low.

The outlines only use absolute ``M``, ``L``, ``Q`` and ``Z`` commands, so they
are converted straight into PDF path operators: no Cairo or other native
library is needed, and fills use DeviceGray, so the output is pure greyscale
unless a colour mode is chosen (``stroke_colours``), which fills with DeviceRGB.
"""

from __future__ import annotations

import hashlib
import math
import re
import zlib
from functools import cache
from pathlib import Path

EM = 1024.0
DESCENT = 124.0  # the em box bottom sits at y = -124 in source units
# PDF points per source unit. Keeps pages small: TeX cannot handle dimensions
# above ~16000 pt, which a long stroke-order strip at 1024 pt per frame exceeds.
PDF_SCALE = 0.1
_TOKEN = re.compile(r"[A-Za-z]|-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


# ---------------------------------------------------------------------------
# Outline geometry
# ---------------------------------------------------------------------------


def _num(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def path_operators(d: str) -> str:
    """Translate SVG path data (absolute M/L/Q/C/Z) into PDF path operators."""
    tokens = _TOKEN.findall(d)
    ops: list[str] = []
    cmd = ""
    cur = start = (0.0, 0.0)
    i = 0

    def take(n: int) -> list[float]:
        nonlocal i
        values = [float(t) for t in tokens[i : i + n]]
        i += n
        return values

    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
            if cmd in "Zz":
                ops.append("h")
                cur = start
                continue
        if cmd == "M":
            cur = start = tuple(take(2))
            ops.append(f"{_num(cur[0])} {_num(cur[1])} m")
            cmd = "L"  # further pairs after M are line-tos
        elif cmd == "L":
            cur = tuple(take(2))
            ops.append(f"{_num(cur[0])} {_num(cur[1])} l")
        elif cmd == "Q":
            qx, qy, x, y = take(4)
            # Exact quadratic -> cubic conversion.
            c1 = (cur[0] + 2 / 3 * (qx - cur[0]), cur[1] + 2 / 3 * (qy - cur[1]))
            c2 = (x + 2 / 3 * (qx - x), y + 2 / 3 * (qy - y))
            ops.append(" ".join(_num(v) for v in (*c1, *c2, x, y)) + " c")
            cur = (x, y)
        elif cmd == "C":
            values = take(6)
            ops.append(" ".join(_num(v) for v in values) + " c")
            cur = (values[4], values[5])
        else:
            raise ValueError(f"Unsupported SVG path command {cmd!r} in {d[:40]}...")
    return "\n".join(ops)


def ink_to_hex(ink: float) -> str:
    """Screen grey for an ink percentage (100 = black, 0 = white)."""
    level = round(255 * (1 - max(0.0, min(100.0, ink)) / 100))
    return f"#{level:02x}{level:02x}{level:02x}"


def outline_polygons(d: str, steps: int = 6) -> list[list[tuple[float, float]]]:
    """Flatten SVG path data into polygons (curves as ``steps`` segments), for on-screen previews."""
    tokens = _TOKEN.findall(d)
    polys: list[list[tuple[float, float]]] = []
    cur = (0.0, 0.0)
    cmd = ""
    i = 0
    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
            if cmd in "Zz":
                continue
        n = {"M": 2, "L": 2, "Q": 4, "C": 6}.get(cmd)
        if n is None:
            raise ValueError(f"Unsupported SVG path command {cmd!r}")
        v = [float(t) for t in tokens[i : i + n]]
        i += n
        if cmd == "M":
            polys.append([(v[0], v[1])])
            cmd = "L"
        elif cmd == "L":
            polys[-1].append((v[0], v[1]))
        elif cmd == "Q":
            (x0, y0), (qx, qy, x, y) = cur, v
            for k in range(1, steps + 1):
                t = k / steps
                a, b, c = (1 - t) ** 2, 2 * (1 - t) * t, t * t
                polys[-1].append((a * x0 + b * qx + c * x, a * y0 + b * qy + c * y))
        else:  # C
            (x0, y0), (c1x, c1y, c2x, c2y, x, y) = cur, v
            for k in range(1, steps + 1):
                t = k / steps
                a, b, c, e = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t**3
                polys[-1].append((a * x0 + b * c1x + c * c2x + e * x, a * y0 + b * c1y + c * c2y + e * y))
        cur = polys[-1][-1]
    return polys


def outline_bbox(strokes: tuple[str, ...]) -> tuple[float, float, float, float]:
    """Approximate ink bounding box (min_x, min_y, max_x, max_y) in source units.

    Every number pair in the (absolute) path data is a point; including the
    Bézier control points errs slightly on the generous side.
    """
    nums = [float(t) for d in strokes for t in _TOKEN.findall(d) if not t.isalpha()]
    xs, ys = nums[0::2], nums[1::2]
    return min(xs), min(ys), max(xs), max(ys)


def placement(strokes: tuple[str, ...], align: str) -> tuple[float, float]:
    """Translation from source units into a 1024 x 1024 page (PDF, y up)."""
    if align == "center":
        min_x, min_y, max_x, max_y = outline_bbox(strokes)
        return EM / 2 - (min_x + max_x) / 2, EM / 2 - (min_y + max_y) / 2
    return 0.0, DESCENT


def shade_inks(count: int, step: float, min_ink: float) -> list[float]:
    """Ink per stroke when shading: first stroke black, then lighter, never below min_ink.

    The step shrinks for characters with many strokes so the sequence stays
    distinguishable all the way down to ``min_ink``.
    """
    if count <= 1:
        return [100.0] * count
    step = min(step, (100.0 - min_ink) / (count - 1))
    return [max(min_ink, 100.0 - i * step) for i in range(count)]


# ---------------------------------------------------------------------------
# Stroke colours and stroke numbers (as in Gendu's handwriting pad)
# ---------------------------------------------------------------------------

COLOUR_MODES = ("plain", "order", "parts")
# One hue per component, in order; the first is also the start of the "order" fade.
PART_HUES = ("E53935", "1E88E5", "43A047", "FB8C00", "8E24AA", "00897B")
FADE_END = "BDBDBD"  # light grey: the last stroke of the fade, still visible on paper
PART_FADE = 0.55  # how far the strokes of one component fade toward FADE_END

RGB = tuple[float, float, float]


def _hex(colour: str) -> RGB:
    return tuple(int(colour[i : i + 2], 16) / 255 for i in (0, 2, 4))


def _to_oklab(rgb: RGB) -> RGB:
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    l = 0.4122214708 * lin[0] + 0.5363325363 * lin[1] + 0.0514459929 * lin[2]
    m = 0.2119034982 * lin[0] + 0.6806995451 * lin[1] + 0.1073969566 * lin[2]
    s = 0.0883024619 * lin[0] + 0.2817188376 * lin[1] + 0.6299787005 * lin[2]
    l, m, s = (math.copysign(abs(v) ** (1 / 3), v) for v in (l, m, s))
    return (
        0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
        1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
        0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s,
    )


def _from_oklab(lab: RGB) -> RGB:
    L, a, b = lab
    l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    lin = (
        4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    )
    out = [12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055 for c in lin]
    return tuple(round(min(1.0, max(0.0, c)), 3) for c in out)


def _lerp(start: str, stop: str, t: float) -> RGB:
    """Colour between two hex colours, mixed in Oklab as Compose's ``lerp`` does."""
    a, b = _to_oklab(_hex(start)), _to_oklab(_hex(stop))
    return _from_oklab(tuple(x + (y - x) * t for x, y in zip(a, b)))


def stroke_colours(count: int, mode: str, groups: tuple[int, ...] | None = None) -> tuple[RGB, ...] | None:
    """RGB (0-1) per stroke for a colour mode; None for "plain" (keep the ink levels).

    * order: red for the first stroke fading to light grey for the last.
    * parts: one hue per top-level component (``groups`` gives each stroke's
      component, -1 for none), fading a little within the component by order.
      Without component data every stroke counts as one component.
    """
    if mode == "plain" or count == 0:
        return None
    if mode == "order":
        return tuple(_lerp(PART_HUES[0], FADE_END, i / (count - 1) if count > 1 else 0.0) for i in range(count))
    if mode != "parts":
        raise ValueError(f"unknown colour mode {mode!r}")
    groups = tuple(max(0, g) for g in (groups or ()))
    if len(groups) != count:
        groups = (0,) * count
    order = list(dict.fromkeys(groups))
    colours = []
    for i, g in enumerate(groups):
        members = [j for j, h in enumerate(groups) if h == g]
        k = members.index(i)
        fade = PART_FADE * k / (len(members) - 1) if len(members) > 1 else 0.0
        colours.append(_lerp(PART_HUES[order.index(g) % len(PART_HUES)], FADE_END, fade))
    return tuple(colours)


NUMBER_RADIUS = 90.0  # source units: the circle round a stroke number (the em is 1024)
NUMBER_GAP = 1.375  # the circle's centre sits this many radii before the stroke's start
NUMBER_LINE = 8.0  # circle outline width, source units


def number_positions(strokes: tuple[str, ...], medians, align: str) -> tuple[tuple[float, float], ...]:
    """Where each stroke's number goes, in source units: just before the stroke's start,
    back along its first median segment, kept inside the em square."""
    dx, dy = placement(strokes, align)
    r, back = NUMBER_RADIUS, NUMBER_RADIUS * NUMBER_GAP
    out = []
    for line in medians:
        (ax, ay), (bx, by) = line[0], line[1] if len(line) > 1 else line[0]
        d = math.hypot(bx - ax, by - ay) or 1.0
        x, y = ax - (bx - ax) / d * back, ay - (by - ay) / d * back
        x = min(max(x + dx, r), EM - r) - dx
        y = min(max(y + dy, r), EM - r) - dy
        out.append((round(x, 1), round(y, 1)))
    return tuple(out)


@cache
def _digits():
    """Latin Modern bold digits: outline, advance and height, in font units."""
    from copybook.fonts import LM_BOLD_12, latin_modern

    font = latin_modern(LM_BOLD_12)
    digits = {}
    for ch in "0123456789":
        g = font.glyph(ch)
        digits[ch] = (font.outline(g), font.advance(g))
    height = font.bounds(font.glyph("0"))[3]
    return digits, height


def _circle(r: float) -> str:
    k = 0.5523 * r
    return (
        f"{_num(r)} 0 m {_num(r)} {_num(k)} {_num(k)} {_num(r)} 0 {_num(r)} c "
        f"{_num(-k)} {_num(r)} {_num(-r)} {_num(k)} {_num(-r)} 0 c "
        f"{_num(-r)} {_num(-k)} {_num(-k)} {_num(-r)} 0 {_num(-r)} c "
        f"{_num(k)} {_num(-r)} {_num(r)} {_num(-k)} {_num(r)} 0 c h"
    )


def _colour(paint: float | RGB, stroke: bool = False) -> str:
    if isinstance(paint, tuple):
        return " ".join(f"{c:.3f}" for c in paint) + (" RG" if stroke else " rg")
    return f"{1 - paint / 100:.3f}" + (" G" if stroke else " g")


def number_content(label: str, x: float, y: float, paint: float | RGB) -> str:
    """A stroke number at (x, y): white disc, outline in the stroke's colour, black digits."""
    digits, height = _digits()
    r = NUMBER_RADIUS
    scale = 0.8 * r / height
    width = sum(digits[c][1] for c in label)
    scale = min(scale, 1.5 * r / width)
    parts = [f"q 1 0 0 1 {_num(x)} {_num(y)} cm", f"1 g {_circle(r)} f", f"{_colour(paint, True)} {_num(NUMBER_LINE)} w {_circle(r - NUMBER_LINE / 2)} S"]
    pen = -width / 2
    parts.append(f"0 g q {scale:.4f} 0 0 {scale:.4f} 0 {_num(-scale * height / 2)} cm")
    for c in label:
        outline, advance = digits[c]
        parts.append(f"q 1 0 0 1 {_num(pen)} 0 cm\n{outline}\nf Q")
        pen += advance
    parts.append("Q Q")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# PDF output
# ---------------------------------------------------------------------------


def minimal_pdf(width: float, height: float, content: str) -> bytes:
    """A single-page PDF of ``width`` x ``height`` source units (scaled by PDF_SCALE)."""
    content = f"{PDF_SCALE} 0 0 {PDF_SCALE} 0 0 cm\n{content}"
    width, height = width * PDF_SCALE, height * PDF_SCALE
    stream = zlib.compress(content.encode("ascii"))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_num(width)} {_num(height)}] "
        f"/Resources << >> /Contents 4 0 R >>".encode(),
        f"<< /Length {len(stream)} /Filter /FlateDecode >>\nstream\n".encode() + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _strokes_content(strokes, inks, dx: float, dy: float, colours=None, numbers=None) -> str:
    parts = [f"q 1 0 0 1 {_num(dx)} {_num(dy)} cm"]
    paints = colours if colours is not None else inks
    for d, paint in zip(strokes, paints):
        parts.append(f"{_colour(paint)}\n{path_operators(d)}\nf")
    for i, (x, y) in enumerate(numbers or ()):
        parts.append(number_content(str(i + 1), x, y, paints[i]))
    parts.append("Q")
    return "\n".join(parts)


def glyph_content(strokes: tuple[str, ...], align: str, inks: list[float], colours=None, numbers=None) -> str:
    """Drawing of one character in source units on a 1024 x 1024 page (PDF, y up).

    ``colours`` (RGB per stroke) replaces the ink levels; ``numbers`` gives the
    position of each stroke's number (see :func:`number_positions`).
    """
    dx, dy = placement(strokes, align)
    return _strokes_content(strokes, inks, dx, dy, colours, numbers)


def glyph_pdf(strokes: tuple[str, ...], align: str, inks: list[float], colours=None, numbers=None) -> bytes:
    """One character, one ink level (0-100) per stroke."""
    return minimal_pdf(EM, EM, glyph_content(strokes, align, inks, colours, numbers))


def stroke_order_content(strokes: tuple[str, ...], align: str, previous_ink: float = 30.0) -> tuple[float, str]:
    """Width (source units) and drawing of a stroke-order strip."""
    dx, dy = placement(strokes, align)
    pitch = EM * 1.2  # frames are separated by a fifth of an em
    frames = [
        _strokes_content(strokes[: i + 1], [previous_ink] * i + [100.0], dx + i * pitch, dy)
        for i in range(len(strokes))
    ]
    return pitch * (len(strokes) - 1) + EM, "\n".join(frames)


def stroke_order_pdf(strokes: tuple[str, ...], align: str, previous_ink: float = 30.0) -> bytes:
    """A strip of frames; frame i shows strokes 1..i with the newest one black."""
    width, content = stroke_order_content(strokes, align, previous_ink)
    return minimal_pdf(width, EM, content)


class GlyphCache:
    """Writes glyph PDFs on demand and reuses them across builds.

    File names hash the PDF bytes, i.e. everything that affects the drawing
    (outlines, alignment, ink levels), so a changed setting can never pick up
    a stale file.
    """

    def __init__(self, directory: Path, align: str):
        self.directory = Path(directory)
        self.align = align
        self.directory.mkdir(parents=True, exist_ok=True)

    def _store(self, char: str, kind: str, pdf: bytes) -> Path:
        digest = hashlib.sha1(pdf).hexdigest()[:10]
        path = self.directory / f"U{ord(char):05X}-{kind}-{digest}.pdf"
        if not path.is_file():
            tmp = path.with_suffix(".part")
            tmp.write_bytes(pdf)
            tmp.replace(path)
        return path

    def glyph_file(self, glyph) -> Path:
        """The PDF for a :class:`copybook.display.StrokeGlyph`."""
        pdf = glyph_pdf(glyph.strokes, self.align, list(glyph.inks), glyph.colours, glyph.numbers)
        return self._store(glyph.char, glyph.kind, pdf)

    def solid(self, char: str, strokes: tuple[str, ...], ink: float = 100.0) -> Path:
        kind = "solid" if ink >= 100 else f"ink{ink:g}"
        return self._store(char, kind, glyph_pdf(strokes, self.align, [ink] * len(strokes)))

    def shaded(self, char: str, strokes: tuple[str, ...], step: float, min_ink: float) -> Path:
        inks = shade_inks(len(strokes), step, min_ink)
        return self._store(char, "shaded", glyph_pdf(strokes, self.align, inks))

    def stroke_order(self, char: str, strokes: tuple[str, ...]) -> Path:
        return self._store(char, "order", stroke_order_pdf(strokes, self.align))
