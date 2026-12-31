import re
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("name", "expected_height"),
    [("small", 24), ("medium", 36), ("font", 48)],
)
def test_header_clock_glyph_bounds_and_centering(name, expected_height):
    source = (Path(__file__).parents[1] / "firmware" / "src" /
              f"dreampad_header_clock_{name}.c").read_text(encoding="utf-8")
    line_height = int(re.search(r"\.line_height = (\d+)", source).group(1))
    baseline = int(re.search(r"\.base_line = (\d+)", source).group(1))
    glyphs = [
        tuple(map(int, match))
        for match in re.findall(
            r"\.adv_w = (\d+), \.box_w = (\d+), \.box_h = (\d+), "
            r"\.ofs_x = (-?\d+), \.ofs_y = (-?\d+)", source
        )
    ]
    assert len(glyphs) == 13
    assert max(glyph[2] for glyph in glyphs[2:12]) == expected_height
    for _, _, height, _, offset_y in glyphs[1:]:
        top = line_height - baseline - height - offset_y
        assert 0 <= top and top + height <= line_height
    glyph_by_character = dict(zip("-0123456789:", glyphs[1:]))
    for text in ["--:--", *(f"{hour:02}:{minute:02}" for hour in range(24) for minute in range(60))]:
        bounds = [glyph_by_character[character] for character in text]
        top = min(line_height - baseline - glyph[2] - glyph[4] for glyph in bounds)
        bottom = max(line_height - baseline - glyph[4] for glyph in bounds)
        y = 12 + (48 - (bottom - top)) // 2 - top
        assert abs((y + top + y + bottom) - (12 + 60)) <= 1
        assert y + top >= 12 and y + bottom <= 60
        assert 35 + (sum(glyph[0] for glyph in bounds) + 15) // 16 < (1024 - 260) // 2
