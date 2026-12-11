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


def test_reference_book_forms():
    for command in ("dense", "rows"):
        f = fields(command)
        assert f["chars"]["long"] and f["chars"]["multiple"]
        assert "file" not in f and "data_dir" not in f


def test_own_font_file():
    from copybook import CopybookError

    with pytest.raises(CopybookError):
        web.use_font_file("Not a font", b"hello")
    if FONT.is_file():
        assert web.use_font_file("Test Kai", FONT.read_bytes()) > 1000


DATA = Path("data/makemeahanzi")


@pytest.mark.skipif(not (DATA / "graphics.sqlite3").is_file(), reason="run `copybook data` first")
def test_shards_answer_like_the_databases(tmp_path):
    import sqlite3

    from copybook.data import HanziData, ShardedHanziData, register_data, write_shards

    write_shards(DATA, tmp_path)
    shards = ShardedHanziData(json.loads((tmp_path / "index.json").read_text()), lambda f: (tmp_path / f).read_bytes())
    with HanziData(DATA) as db:
        chars = {r[0] for r in sqlite3.connect(DATA / "graphics.sqlite3").execute("SELECT hanzi FROM graphics")}
        chars |= {r[0] for r in sqlite3.connect(DATA / "dictionary.sqlite3").execute("SELECT hanzi FROM entries")}
        for ch in sorted(chars) + ["a", "ab", "\U0010ffff"]:
            assert shards.readings(ch) == db.readings(ch), ch
            assert shards.strokes(ch) == db.strokes(ch), ch
            if len(ch) == 1:
                assert shards.medians(ch) == db.medians(ch), ch
                assert shards.groups(ch) == db.groups(ch), ch

    if FONT.is_file():  # and a whole book built from them is the same file
        web.use_font_file("Test Kai", FONT.read_bytes())
        for values in (
            {"chars": "永和九年 学习", "paper": "a6"},
            {"chars": "永和九年 学习", "paper": "a6", "stroke_colours": "parts", "stroke_numbers": True},
        ):
            values = json.dumps(values)
            from_db = web.build("dense", values, "Test Kai", data_dir=str(DATA), book_id="t1")
            try:
                web.use_data_shards((tmp_path / "index.json").read_text(), lambda f: (tmp_path / f).read_bytes())
                from_shards = web.build("dense", values, "Test Kai", book_id="t1")
            finally:
                register_data(None)
            assert from_db["ok"] and from_shards["ok"], from_db["log"] + from_shards["log"]
            assert from_db["files"] == from_shards["files"]
