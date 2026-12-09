import hashlib
from pathlib import Path

import pytest

from ai_intelligence_lab.fairtriage.benchmark.triage_error_run import main, run

CELL = "b1_a2_w60"


def test_run_is_repeatable_and_clean_at_rate_zero() -> None:
    seeds = tuple(range(1, 151))
    first = run(seeds, (CELL,), (0.0, 0.2))
    assert first == run(seeds, (CELL,), (0.0, 0.2))
    clean, noisy = first[CELL]
    assert clean["misclassified"] == 0.0
    assert clean["red_seen_as_other"] == 0.0
    assert noisy["misclassified"] > 0.0


def test_main_saves_a_file_whose_digest_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "result.json"
    assert main(["--first", "1", "--count", "150", "--out", str(out)]) == 0
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    assert f"sha256 {digest}" in capsys.readouterr().out
