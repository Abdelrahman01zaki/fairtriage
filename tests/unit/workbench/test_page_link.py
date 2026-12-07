from pathlib import Path

from ai_intelligence_lab.workbench import api

PAGE = Path(api.__file__).parent / "static" / "index.html"


def test_the_page_reads_and_writes_its_state_in_the_link():
    html = PAGE.read_text(encoding="utf-8")

    assert "new URLSearchParams(location.hash.slice(1))" in html
    assert "history.replaceState(" in html
    assert "{ grid, cell, seed, alloc, stay }" in html


def test_the_page_never_builds_markup_from_text():
    assert "innerHTML" not in PAGE.read_text(encoding="utf-8")


def test_reading_the_link_does_not_call_itself():
    html = PAGE.read_text(encoding="utf-8")

    body = html.split("function readHash() {", 1)[1].split("\n}\n", 1)[0]

    assert "readHash()" not in body
