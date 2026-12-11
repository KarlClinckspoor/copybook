import io

import pytest
from pypdf import PdfReader

from copybook import glyphs

SQUARE = ("M 100 0 L 300 0 L 300 200 L 100 200 Z",)


def test_quadratic_becomes_cubic():
    ops = glyphs.path_operators("M 0 0 Q 30 60 90 0 Z")
    assert ops.splitlines() == ["0 0 m", "20 40 50 40 90 0 c", "h"]


def test_unsupported_command():
    with pytest.raises(ValueError):
        glyphs.path_operators("M 0 0 A 1 1 0 0 1 5 5")


def test_design_alignment_uses_the_900_baseline():
    # Source y = -124 (em bottom) must land on the page bottom.
    assert glyphs.placement(SQUARE, "design") == (0.0, 124.0)


def test_center_alignment_centres_the_ink():
    dx, dy = glyphs.placement(SQUARE, "center")
    assert (200 + dx, 100 + dy) == (512, 512)


def test_shade_inks():
    assert glyphs.shade_inks(3, 20, 35) == [100, 80, 60]
    many = glyphs.shade_inks(20, 20, 35)
    assert many[0] == 100 and many[-1] == pytest.approx(35)
    assert all(a > b for a, b in zip(many, many[1:]))  # still distinguishable


def test_glyph_pdf_is_valid():
    reader = PdfReader(io.BytesIO(glyphs.glyph_pdf(SQUARE, "design", [100])))
    box = reader.pages[0].mediabox
    assert float(box.width) == pytest.approx(102.4)
    assert b" g\n" in reader.pages[0].get_contents().get_data()  # DeviceGray fill


def test_stroke_order_strip_width():
    pdf = glyphs.stroke_order_pdf(SQUARE * 3, "design")
    width = float(PdfReader(io.BytesIO(pdf)).pages[0].mediabox.width)
    assert width == pytest.approx((1024 * 1.2 * 2 + 1024) * glyphs.PDF_SCALE, abs=0.1)


def test_cache_key_changes_with_settings(tmp_path):
    cache = glyphs.GlyphCache(tmp_path, "design")
    a = cache.shaded("学", SQUARE * 4, step=20, min_ink=35)
    b = cache.shaded("学", SQUARE * 4, step=10, min_ink=35)
    assert a != b and a.is_file() and b.is_file()
    assert cache.shaded("学", SQUARE * 4, step=20, min_ink=35) == a


def test_plain_colours_keep_the_grey_drawing():
    assert glyphs.stroke_colours(3, "plain") is None
    grey = glyphs.glyph_content(SQUARE * 2, "design", [100.0, 40.0])
    assert "0.000 g" in grey and "0.600 g" in grey and " rg" not in grey


def test_order_colours_fade_from_red_to_grey():
    colours = glyphs.stroke_colours(4, "order")
    assert max(abs(a - b) for a, b in zip(colours[0], glyphs._hex("E53935"))) < 0.005
    assert max(abs(a - b) for a, b in zip(colours[-1], glyphs._hex("BDBDBD"))) < 0.005
    assert glyphs.stroke_colours(1, "order") == (colours[0],)


def test_parts_colours_follow_the_components():
    colours = glyphs.stroke_colours(5, "parts", (0, 0, 1, 1, 1))
    red, blue = glyphs._hex("E53935"), glyphs._hex("1E88E5")
    assert max(abs(a - b) for a, b in zip(colours[0], red)) < 0.005
    assert max(abs(a - b) for a, b in zip(colours[2], blue)) < 0.005
    assert colours[1] != colours[0] and colours[3] != colours[2]  # fading within a component
    # No component data: one component, so every stroke starts from the first hue.
    assert glyphs.stroke_colours(2, "parts", None)[0] == colours[0]
    content = glyphs.glyph_content(SQUARE * 5, "design", [100.0] * 5, colours)
    assert content.count(" rg") == 5 and " g\n" not in content


def test_numbers_sit_before_each_stroke_start_inside_the_em():
    medians = (((500, 400), (700, 400)), ((10, 880), (10, 700)))
    (x1, y1), (x2, y2) = glyphs.number_positions(SQUARE * 2, medians, "design")
    r = glyphs.NUMBER_RADIUS
    assert y1 == 400 and x1 == pytest.approx(500 - r * glyphs.NUMBER_GAP, abs=0.1)
    assert x2 + 0 >= r and y2 + 124 <= glyphs.EM - r  # pushed back inside the em square
    content = glyphs.glyph_content(SQUARE * 2, "design", [100.0, 100.0], numbers=((x1, y1), (x2, y2)))
    assert content.count(" S") == 2  # one outlined disc per stroke
    PdfReader(io.BytesIO(glyphs.minimal_pdf(glyphs.EM, glyphs.EM, content))).pages[0].extract_text()
