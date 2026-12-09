import ast
from pathlib import Path

import pytest

import ai_intelligence_lab

FORBIDDEN_FROM_SRC = ("apps",)


def _imported_names(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                continue
            module = node.module or ""
            yield module
            for alias in node.names:
                yield f"{module}.{alias.name}"


def _is_forbidden(name, root_names):
    return any(name == r or name.startswith(r + ".") for r in root_names)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import apps", True),
        ("import apps.api.main", True),
        ("from apps import api", True),
        ("from apps.api import main", True),
        ("import apps.api as a", True),
        ("import os", False),
        ("from ai_intelligence_lab import workbench", False),
    ],
)
def test_the_detector_catches_every_import_form(source, expected):
    names = _imported_names(ast.parse(source))
    found = any(_is_forbidden(n, FORBIDDEN_FROM_SRC) for n in names)
    assert found is expected


def test_the_package_never_imports_apps():
    root = Path(ai_intelligence_lab.__file__).parent
    offenders = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        offenders.extend(
            f"{path.name}: {name}"
            for name in _imported_names(tree)
            if _is_forbidden(name, FORBIDDEN_FROM_SRC)
        )
    assert offenders == []
