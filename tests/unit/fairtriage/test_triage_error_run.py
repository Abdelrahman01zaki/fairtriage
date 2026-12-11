import hashlib
from pathlib import Path

import pytest

from ai_intelligence_lab.fairtriage.benchmark.triage_error_run import (
    _error_shares,
    main,
    run,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec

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


def test_error_shares_use_none_for_absent_class_denominators() -> None:
    only_green = ScenarioSpec(
        casualties=4,
        hospitals=1,
        beds_per_hospital=2,
        ambulances=1,
        junctions=3,
        extra_roads=0,
        category_weights=((TriageCategory.GREEN, 1.0),),
    )
    only_red = ScenarioSpec(
        casualties=4,
        hospitals=1,
        beds_per_hospital=2,
        ambulances=1,
        junctions=3,
        extra_roads=0,
        category_weights=((TriageCategory.RED, 1.0),),
    )

    no_red = _error_shares(only_green, (0, 1), 0.0)
    no_other = _error_shares(only_red, (0, 1), 0.0)

    assert no_red["misclassified"] == 0.0
    assert no_red["red_seen_as_other"] is None
    assert no_red["other_seen_as_red"] == 0.0
    assert no_other["misclassified"] == 0.0
    assert no_other["red_seen_as_other"] == 0.0
    assert no_other["other_seen_as_red"] is None
