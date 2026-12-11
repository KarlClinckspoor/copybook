"""copybook in Pyodide (Node) gives byte-identical files to copybook run natively.

Needs Node and a site built with ``uv run python tools/build_web.py`` (``_site``,
or ``COPYBOOK_SITE``). Skipped otherwise.
"""

import json
import os
import shutil
import subprocess
import zlib
from pathlib import Path

import pytest

from copybook import web
from copybook.data import register_data

HERE = Path(__file__).parent
SITE = Path(os.environ.get("COPYBOOK_SITE", "_site"))

pytestmark = [
    pytest.mark.skipif(shutil.which("node") is None, reason="node not installed"),
    pytest.mark.skipif(not (SITE / "manifest.json").is_file(), reason="build the site first: tools/build_web.py"),
]


@pytest.fixture(autouse=True)
def _forget_shards():
    yield
    register_data(None)


def native(case: dict, manifest: dict) -> dict[str, bytes]:
    for family, base in manifest["fonts"].items():
        folder = SITE / base
        web.use_font_pieces(family, (folder / "index.json").read_text(encoding="utf-8"),
                            lambda file, folder=folder: (folder / file).read_bytes())
    data = SITE / manifest["data"]
    web.use_data_shards((data / "index.json").read_text(encoding="utf-8"), lambda file: (data / file).read_bytes())
    font = case.get("font", manifest["default_font"])
    if "own_font" in case:
        font = "Your font: test"
        web.use_font_file(font, zlib.decompress((SITE / case["own_font"]).read_bytes()))
    result = web.build(case["command"], json.dumps(case["values"]), font, book_id="web001")
    assert result["ok"], result["log"]
    return result["files"]


def test_pyodide_matches_native(tmp_path, monkeypatch):
    out = tmp_path / "pyodide"
    run = subprocess.run(["node", str(HERE / "run_pyodide.mjs"), str(SITE), str(out)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-3000:]
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1767312000")
    manifest = json.loads((SITE / "manifest.json").read_text(encoding="utf-8"))
    for case in json.loads((HERE / "cases.json").read_text(encoding="utf-8")):
        files = native(case, manifest)
        browser = {p.name: p.read_bytes() for p in (out / case["name"]).iterdir()}
        assert sorted(browser) == sorted(files), case["name"]
        for name, data in files.items():
            assert browser[name] == data, f"{case['name']}: {name} differs between Pyodide and native"
