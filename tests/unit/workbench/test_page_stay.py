import re
from pathlib import Path

from ai_intelligence_lab.workbench import api

PAGE = Path(api.__file__).parent / "static" / "index.html"


def test_the_page_offers_exactly_the_stays_the_api_accepts():
    html = PAGE.read_text(encoding="utf-8")

    select = re.search(r'<select id="stay">(.*?)</select>', html, re.DOTALL)

    assert select is not None
    values = re.findall(r'value="([^"]*)"', select.group(1))
    assert values[0] == ""
    assert sorted(values[1:]) == sorted(api.STAYS)


def test_the_page_sends_the_chosen_stay_with_every_request():
    html = PAGE.read_text(encoding="utf-8")

    assert '"&stay_minutes=" + encodeURIComponent(stay)' in html
