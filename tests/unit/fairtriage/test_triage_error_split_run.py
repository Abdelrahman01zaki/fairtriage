import hashlib
from pathlib import Path

import pytest

from ai_intelligence_lab.fairtriage.benchmark.triage_error_split_run import (
    main,
    run,
)

CELL = "b1_a2_w60"


def test_run_is_repeatable_and_directions_add_up() -> None:
    seeds = tuple(range(1, 151))
    first = run(seeds, (CELL,), (0.0, 0.2))
    assert first == run(seeds, (CELL,), (0.0, 0.2))
    rows = {(r["error_rate"], r["direction"]): r for r in first[CELL]}
    for direction in ("both", "under", "over"):
        assert rows[(0.0, direction)]["changed_share"] == 0.0
    both = float(rows[(0.2, "both")]["changed_share"])
    under = float(rows[(0.2, "under")]["changed_share"])
    over = float(rows[(0.2, "over")]["changed_share"])
    assert both == pytest.approx(under + over, abs=1e-5)


def test_main_saves_a_file_whose_digest_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "split.json"
    assert main(["--first", "1", "--count", "150", "--out", str(out)]) == 0
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    assert f"sha256 {digest}" in capsys.readouterr().out
