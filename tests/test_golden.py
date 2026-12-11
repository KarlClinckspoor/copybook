"""Pixel comparison of the PDF engine with XeLaTeX (``tests/golden/run.py``).

Slow: builds every case with both engines. Needs XeLaTeX, pdftoppm, a Chinese
font file (``COPYBOOK_TEST_FONT``, default AR PL UKai) and ``copybook data``.
"""

import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "golden"))

import run  # noqa: E402

FONT = Path(os.environ.get("COPYBOOK_TEST_FONT", run.DEFAULT_FONT))
DATA = Path("data/makemeahanzi")

pytestmark = [
    pytest.mark.latex,
    pytest.mark.skipif(shutil.which("xelatex") is None, reason="xelatex not installed"),
    pytest.mark.skipif(shutil.which("pdftoppm") is None, reason="pdftoppm (poppler) not installed"),
    pytest.mark.skipif(not FONT.is_file(), reason="set COPYBOOK_TEST_FONT to a Chinese font file"),
    pytest.mark.skipif(not (DATA / "graphics.sqlite3").is_file(), reason="run `copybook data` first"),
]


@pytest.mark.parametrize("case", [c.name for c in run.CASES])
def test_matches_xelatex(case):
    problems = run.check(run.BY_NAME[case], str(FONT), Path("output/golden"), DATA, None)
    assert not problems, "\n".join(problems)
