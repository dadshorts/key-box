"""Brand rules for the 1.3 approval window (BRAND-01, 02, 03, 06), checked on
the code and the tokens. Screenshots for BRAND-02, 03 and 05 come from
tests/screens_approval.py, run by hand on Windows.
"""

import re
import sys
from pathlib import Path

import pytest

from keybox.core import brand

SRC = Path(__file__).resolve().parent.parent / "src" / "keybox"
# The window code: everything that decides or draws the 1.3 approval moment.
WINDOW_CODE = [SRC / "platform" / "windows" / "approval.py", SRC / "core" / "moment.py"]
HEX = re.compile(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?(?:[0-9a-fA-F]{2})?\b")
TOKENS = ("paper", "wash", "divider", "edge", "soft", "ink", "odd", "on_odd")


def test_brand01_no_hex_color_in_the_window_code():
    found = {path.name: HEX.findall(path.read_text(encoding="utf-8")) for path in WINDOW_CODE}
    assert found == {path.name: [] for path in WINDOW_CODE}


def test_brand01_every_mode_has_all_eight_tokens_from_the_one_file():
    for mode in brand.MODES:
        assert sorted(brand.colors(mode)) == sorted(TOKENS)
    assert brand.colors("light")["odd"] == brand.colors("dark")["odd"] == "#e6007a"
    assert brand.colors("contrast_theme")["odd"] == "SystemHighlight"


def test_brand02_magenta_only_in_the_odd_moment():
    everyday = {token for fg, bg, _ in brand.paint("everyday").values() for token in (fg, bg)}
    odd = {token for fg, bg, _ in brand.paint("odd").values() for token in (fg, bg)}
    assert "odd" not in everyday and "on_odd" not in everyday
    assert "odd" in odd
    # the three accent places: a 4 px bar, the card, the folder name to type
    assert {part for part, (fg, bg, _) in brand.paint("odd").items() if fg == "odd"} == {
        "bar", "card", "word"}


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("kind", ["everyday", "odd"])
def test_brand03_every_pair_the_window_paints_has_enough_contrast(mode, kind):
    colors = brand.colors(mode)
    low = {}
    for part, (fg, bg, size) in brand.paint(kind).items():
        ratio = brand.contrast(colors[fg], colors[bg])
        if ratio < brand.MINIMUM[size]:
            low[part] = round(ratio, 2)
    assert low == {}


def test_contrast_matches_the_brand_table():
    light, dark = brand.colors("light"), brand.colors("dark")
    assert round(brand.contrast(light["ink"], light["paper"]), 2) == 17.83
    assert round(brand.contrast(light["odd"], light["paper"]), 2) == 4.52
    assert round(brand.contrast(dark["odd"], dark["paper"]), 2) == 3.74


def test_brand06_fonts_are_the_named_ones_then_the_named_fallbacks():
    assert brand.font_candidates("words") == ["Segoe UI Variable Text", "Segoe UI"]
    assert brand.font_candidates("title") == ["Segoe UI Variable Display Semib", "Segoe UI Semibold"]
    assert brand.font_candidates("exact") == ["Cascadia Mono", "Consolas"]
    assert brand.font_candidates("exact_strong") == ["Cascadia Mono SemiBold", "Consolas"]
    every = {"Segoe UI Variable Text", "Segoe UI", "Arial"}
    assert brand.choose_family(["Segoe UI Variable Text", "Segoe UI"], every) == "Segoe UI Variable Text"
    assert brand.choose_family(["Segoe UI Variable Text", "Segoe UI"], {"segoe ui", "Arial"}) == "segoe ui"
    assert brand.choose_family(["Cascadia Mono", "Consolas"], {"Arial"}) is None  # never Arial


def test_sizes_are_negative_pixels_times_the_display_scale():
    assert brand.px("text", 1.0) == -18 and brand.px("big", 1.5) == -36 and brand.px("small", 1.25) == -18


def test_brand06_tk_reports_the_font_it_actually_drew_with():
    """Asks Tk on this machine (a hidden root: no window is shown)."""
    tkinter = pytest.importorskip("tkinter")
    try:
        root = tkinter.Tk()
    except tkinter.TclError:
        pytest.skip("no display")
    root.withdraw()
    try:
        from keybox.platform.windows import approval

        fonts = approval._fonts(root, 1.0)
        used = dict(approval.FONTS_USED)
        assert sorted(used) == sorted(brand.FONT_JOBS)
        # key names are drawn with the exact_strong font, and Tk says which family that is
        assert fonts["card"].actual("family") == used["exact_strong"]
        assert fonts["mono"].actual("family") == used["exact"]
        if sys.platform == "win32":
            for job, family in used.items():
                assert family in brand.font_candidates(job), (job, family)
            assert used["exact_strong"].startswith("Cascadia Mono")
    finally:
        root.destroy()
