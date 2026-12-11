"""Golden cases: the same build with XeLaTeX and with the built-in PDF engine.

Each case is a copybook command line (without output options). ``pages`` says
which check applies to each page of the result:

* ``grid``: grids and stroke glyphs; must match within a pixel at 300 dpi.
* ``text``: pages with typeset text (cover, index); same page count, ink in the
  same place to within 0.5 mm.

Pages not listed are ``grid`` pages. Page numbers in the footer count as small
text on grid pages and are allowed for by the grid limits.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# A passage with common characters, several readings per letter and a
# character Make Me a Hanzi has no outline for (𠀀), which falls back to the font.
# Characters that share readings, so index entries run over several lines and pages.
SAME_READINGS = "一衣医依仪夷宜姨移遗疑乙已以蚁倚椅义亿忆艺议亦异役译易疫益谊意毅翼十石时识实拾食史使始驶示士世市式事室视试是适释"
TEXT = "永和九年岁在癸丑暮春之初会于会稽山阴之兰亭修禊事也群贤毕至少长咸集此地有崇山峻岭茂林修竹又有清流激湍映带左右"


@dataclass(frozen=True)
class Case:
    name: str
    args: tuple[str, ...]
    text_pages: tuple[int, ...] = ()  # 1-based pages checked as text pages (index, cover, blank with folio)
    font_pages: tuple[int, ...] = ()  # grid pages with characters typeset from the font (hinting differs)
    env: dict = field(default_factory=dict)


CASES = [
    # (a) practice sheets
    Case("practice-mi-markers", ("practice", "--pages", "3", "--page-numbers", "--book-id", "abc123"), text_pages=(1,)),
    *[
        Case(f"practice-{pattern}-{cell}", ("practice", "--pages", "1", "--pattern", pattern, "--cell", cell, "--no-markers"))
        for pattern, cell in (("blank", "10"), ("tian", "15"), ("hui", "22"), ("hui-tall", "15"), ("mi", "22"))
    ],
    Case("practice-a4-fill", ("practice", "--pages", "2", "--paper", "a4", "--fit", "fill", "--page-numbers",
                              "--pattern", "hui", "--no-markers")),
    # (b) dense reference book: index (roman numbers), blank verso, body
    Case("dense", ("dense", "--chars", TEXT, "--pattern", "hui", "--no-markers"), text_pages=(1, 2)),
    Case("dense-markers-shade", ("dense", "--chars", TEXT[:30], "--shade-strokes", "--index-columns", "2",
                                 "--book-id", "d00d00"), text_pages=(1, 2)),
    Case("dense-font-center", ("dense", "--chars", TEXT[:20] + "𠀀", "--order", "input", "--no-index",
                               "--align", "center", "--no-markers"), font_pages=(1,)),
    Case("dense-font-glyphs", ("dense", "--chars", TEXT[:24], "--glyphs", "font", "--no-markers"),
         text_pages=(1, 2), font_pages=(3,)),
    Case("dense-parts-numbers", ("dense", "--chars", TEXT[:20], "--order", "input", "--no-index", "--cell", "25",
                                 "--stroke-colours", "parts", "--stroke-numbers", "--no-markers")),
    Case("dense-order-shade", ("dense", "--chars", TEXT[:12], "--order", "input", "--no-index",
                               "--stroke-colours", "order", "--shade-strokes", "--align", "center", "--no-markers")),
    Case("dense-index-long", ("dense", "--chars", SAME_READINGS + TEXT, "--paper", "a6", "--index-columns", "3",
                              "--cell", "20", "--no-markers"), text_pages=(1, 2)),
    # (c) rows copybook
    Case("rows", ("rows", "--chars", TEXT[:12], "--no-markers"), text_pages=(1, 2)),
    Case("rows-markers", ("rows", "--chars", TEXT[:8], "--traces", "0", "--band", "0", "--book-id", "cafe01"),
         text_pages=(1, 2)),
    Case("rows-parts-numbers", ("rows", "--chars", TEXT[:8], "--stroke-colours", "parts", "--stroke-numbers",
                                "--no-markers", "--no-index")),
    Case("rows-no-stroke-order", ("rows", "--chars", TEXT[:8], "--no-stroke-order", "--no-markers", "--no-index")),
]

BY_NAME = {case.name: case for case in CASES}
