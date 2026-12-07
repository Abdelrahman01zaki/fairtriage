import ast
from pathlib import Path

import ai_intelligence_lab


def test_nothing_outside_the_workbench_imports_it():
    root = Path(ai_intelligence_lab.__file__).parent
    offenders = []
    for path in sorted(root.rglob("*.py")):
        if "workbench" in path.relative_to(root).parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            offenders.extend(
                f"{path.name}: {name}"
                for name in names
                if name.startswith("ai_intelligence_lab.workbench")
            )

    assert offenders == []
