from pathlib import Path

from ai_intelligence_lab.workbench import api

PAGE = Path(api.__file__).parent / "static" / "index.html"


def test_timeline_labels_carry_the_category_letter():
    html = PAGE.read_text(encoding="utf-8")

    assert 't.casualty_id + "\\u00b7" + t.category.charAt(0)' in html
    assert "R red, Y yellow, G green, B black" in html


def test_small_means_are_not_shown_as_zero():
    html = PAGE.read_text(encoding="utf-8")

    assert "meanText(c.mean)" in html
    assert "mean.toPrecision(1)" in html
