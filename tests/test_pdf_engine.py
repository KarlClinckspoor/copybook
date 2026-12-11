"""The direct PDF engine (``--engine pdf``): no XeLaTeX needed, only a Kai font.

The pixel comparison with XeLaTeX is in ``tests/golden`` (``test_golden.py``).
"""

import os
import shutil
from pathlib import Path

import pytest
from pypdf import PdfReader

from copybook.cli import main
from copybook.display import IndexBlock, IndexEntry
from copybook.fonts import Font, TextShaper
from copybook import textlayout

DATA = Path("data/makemeahanzi/graphics.sqlite3")
FONT = Path(os.environ.get("COPYBOOK_TEST_FONT", "/usr/share/fonts/truetype/arphic/ukai.ttc"))

pytestmark = pytest.mark.skipif(not FONT.is_file(), reason="set COPYBOOK_TEST_FONT to a Chinese font file")


def build(tmp_path, *args, name="out.pdf"):
    out = tmp_path / name
    env = os.environ.get("SOURCE_DATE_EPOCH")
    os.environ["SOURCE_DATE_EPOCH"] = "1767312000"
    try:
        code = main([*args, "--font", str(FONT), "--engine", "pdf", "-o", str(out),
                     "--build-dir", str(tmp_path / "build"), "--cache-dir", str(tmp_path / "cache")])
    finally:
        if env is None:
            del os.environ["SOURCE_DATE_EPOCH"]
        else:
            os.environ["SOURCE_DATE_EPOCH"] = env
    assert code == 0
    return out


def test_practice_without_tex(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "xelatex" else shutil.which(name))
    out = build(tmp_path, "practice", "--pages", "2", "--pattern", "mi", "--page-numbers")
    assert len(PdfReader(out).pages) == 3  # cover + 2


def test_repeatable(tmp_path):
    args = ("practice", "--pages", "1", "--book-id", "abc123")  # a fixed id: new books get a random one
    a = build(tmp_path, *args, name="a.pdf")
    b = build(tmp_path, *args, name="b.pdf")
    assert a.read_bytes() == b.read_bytes()


@pytest.mark.skipif(not DATA.is_file(), reason="run `copybook data` first")
@pytest.mark.parametrize("kind", ["dense", "rows"])
def test_books(tmp_path, kind):
    reader = PdfReader(build(tmp_path, kind, "--chars", "学习书法永"))
    assert len(reader.pages) >= 3


def _index(n_letters: int, per_letter: int) -> IndexBlock:
    groups = []
    page = 1
    for i in range(n_letters):
        letter = chr(ord("A") + i)
        entries = tuple(IndexEntry(f"{letter.lower()}a", "永和九年岁在癸丑暮春"[: 1 + k % 9], page + k)
                        for k in range(per_letter))
        groups.append((letter, entries))
    return IndexBlock("索引", 3, tuple(groups))


@pytest.mark.parametrize("size", [(2, 3), (8, 12), (20, 30)])
def test_index_columns_fit(size):
    shaper = TextShaper(Font(str(FONT)))
    width, height = 300.0, 500.0
    pages = textlayout.layout_index_pages(_index(*size), width, height, shaper)
    col_width = (width - 2 * textlayout.COLUMNSEP) / 3
    seen = 0
    for n, page in enumerate(pages):
        assert (page.title is not None) == (n == 0)
        for x, top, col in page.columns:
            seen += len(col.lines)
            for line, baseline in zip(col.lines, col.baselines):
                assert top + baseline <= height + textlayout.LINESKIP + 1e-6
                for part in line.parts:
                    assert part.x + part.line.width <= col_width + 1e-6
            if col.lines:
                assert col.lines[-1].break_after  # a letter never ends a column
    expected = textlayout.index_lines(_index(*size), col_width, shaper)
    assert seen == len(expected)
