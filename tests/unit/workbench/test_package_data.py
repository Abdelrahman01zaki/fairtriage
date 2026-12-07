import tomllib
from pathlib import Path

from ai_intelligence_lab import workbench

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = "ai_intelligence_lab.workbench"
SHIPPED = {"static/index.html", "data/grid_summary.json"}


def test_the_page_and_the_summary_are_declared_as_package_data():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    patterns = tomllib.loads(text)["tool"]["setuptools"]["package-data"][PACKAGE]
    folder = Path(workbench.__file__).parent

    matched = {
        path.relative_to(folder).as_posix()
        for pattern in patterns
        for path in folder.glob(pattern)
    }

    assert matched >= SHIPPED
