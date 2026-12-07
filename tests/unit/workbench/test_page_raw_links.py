from pathlib import Path

from ai_intelligence_lab.workbench import api

PAGE = Path(api.__file__).parent / "static" / "index.html"


def test_the_page_links_to_the_raw_replies_of_the_shown_run():
    html = PAGE.read_text(encoding="utf-8")

    assert '<p id="raw"' in html
    assert "rawLinks(base, alloc);" in html
