"""The web bridge (copybook.web), run natively: form description and builds."""

import json
import os
from pathlib import Path

import pytest

from copybook import web

FONT = Path(os.environ.get("COPYBOOK_TEST_FONT", "/usr/share/fonts/truetype/arphic/ukai.ttc"))


def fields(command):
    spec = json.loads(web.form(command))
    return {f["name"]: f for g in spec["groups"] for f in g["fields"]}


def test_form_comes_from_the_cli():
    f = fields("practice")
    assert f["pattern"]["kind"] == "choice" and "mi" in f["pattern"]["choices"]
    assert f["cell"]["kind"] == "number" and f["cell"]["default"] == 15.0
    assert f["pages"]["integer"]
    # markers, cover and sidecar start switched off on the web
    assert f["no_markers"]["invert"] and f["no_markers"]["default"] is False
    for hidden in ("output", "engine", "font", "build_dir", "book_id"):
        assert hidden not in f


def test_arguments():
    argv = web.arguments("practice", {"pages": 3, "pattern": "hui", "page_numbers": True, "landscape": False})
    assert argv == ["practice", "--pages", "3", "--pattern", "hui", "--page-numbers"]
    with pytest.raises(ValueError):
        web.arguments("practice", {"output": "/etc/passwd"})


@pytest.mark.skipif(not FONT.is_file(), reason="set COPYBOOK_TEST_FONT to a Chinese font file")
def test_build_practice():
    web.use_font_file("Test Kai", FONT.read_bytes())
    result = web.build("practice", json.dumps({"pages": 2, "impose": True}), "Test Kai")
    assert result["ok"], result["log"]
    assert sorted(result["files"]) == ["practice.pdf", "practice_booklet.pdf"]  # no markers, so no sidecar
    result = web.build("practice", json.dumps({"pages": 1, "no_markers": False}), "Test Kai")
    assert result["ok"], result["log"]
    assert any(name.endswith(".geometry.json") for name in result["files"])


def test_build_reports_errors():
    result = web.build("practice", json.dumps({"cell": 100}), "Test Kai")
    assert not result["ok"] and "Cell size" in result["log"]
