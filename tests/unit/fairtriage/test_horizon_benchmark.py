"""horizon_waits on RunRecord, and the category_horizon_wait metric.

The synthetic-record tests check the metric function in isolation, the same
way test_comparison.py does. The two simulation-based tests check real
properties of horizon_fairness as seen through the runner.
"""

import pytest

from ai_intelligence_lab.allocation.greedy import greedy_allocate
from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    category_horizon_gini,
    category_horizon_wait,
)
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.benchmark.records import (
    SCHEMA_VERSION,
    RunRecord,
    generation_manifest,
    generation_manifest_json,
    spec_hash,
)
from ai_intelligence_lab.fairtriage.benchmark.runner import DEFAULT_HORIZON, run_once
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import HorizonWaits
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    normalize_fixed_quotas,
)

_SPEC = ScenarioSpec()
_GREEDY = Policy("greedy", greedy_allocate)


def _record(horizon_waits=()):
    return RunRecord(SCHEMA_VERSION, "s", "h", 1, "p", 0, 0, 1.0, (), horizon_waits)


def test_category_horizon_gini_is_none_when_the_category_is_absent():
    waits = (HorizonWaits(TriageCategory.RED, 2, 7.5, 0.1),)

    assert category_horizon_gini(TriageCategory.BLACK)(_record(waits)) is None


def test_category_horizon_gini_is_none_without_legacy_horizon_data():
    assert category_horizon_gini(TriageCategory.RED)(_record()) is None


@pytest.mark.parametrize("count, stored_gini", [(0, 0.0), (1, None), (1, 0.0)])
def test_category_horizon_gini_is_none_with_fewer_than_two_observations(
    count, stored_gini
):
    waits = (HorizonWaits(TriageCategory.RED, count, 7.5, stored_gini),)

    assert category_horizon_gini(TriageCategory.RED)(_record(waits)) is None


def test_category_horizon_gini_returns_the_stored_value_with_two_observations():
    waits = (HorizonWaits(TriageCategory.RED, 2, 7.5, 0.375),)

    assert category_horizon_gini(TriageCategory.RED)(_record(waits)) == 0.375


def test_category_horizon_wait_reads_the_stored_mean():
    waits = (HorizonWaits(TriageCategory.RED, 3, 7.5, 0.1),)

    assert category_horizon_wait(TriageCategory.RED)(_record(waits)) == 7.5


def test_category_horizon_wait_is_none_when_category_is_absent():
    waits = (HorizonWaits(TriageCategory.RED, 3, 7.5, 0.1),)

    assert category_horizon_wait(TriageCategory.BLACK)(_record(waits)) is None


def test_old_records_default_to_no_horizon_waits():
    assert _record().horizon_waits == ()


def test_horizon_waits_cover_every_casualty_not_just_served():
    record = run_once("default", _SPEC, seed=1, policy=_GREEDY)

    assert sum(item.count for item in record.horizon_waits) == _SPEC.casualties


def test_run_once_is_deterministic_with_horizon_waits():
    first = run_once("default", _SPEC, seed=1, policy=_GREEDY)
    second = run_once("default", _SPEC, seed=1, policy=_GREEDY)

    assert first == second


def test_a_horizon_smaller_than_the_report_window_is_rejected():
    with pytest.raises(ValueError, match="horizon"):
        run_once("default", _SPEC, seed=1, policy=_GREEDY, horizon=5.0)


def test_old_records_have_no_recorded_horizon():
    assert _record().horizon == 0.0


def test_run_once_records_the_horizon_it_used():
    default = run_once("default", _SPEC, seed=1, policy=_GREEDY)
    longer = run_once("default", _SPEC, seed=1, policy=_GREEDY, horizon=2000.0)

    assert default.horizon == DEFAULT_HORIZON
    assert longer.horizon == 2000.0


def test_fixed_quota_run_once_is_reproducible_and_records_exact_counts():
    quotas = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }
    spec = ScenarioSpec(casualties=8)

    first = run_once(
        "balanced",
        spec,
        seed=51,
        policy=_GREEDY,
        fixed_quotas=quotas,
    )
    repeated = run_once(
        "balanced",
        spec,
        seed=51,
        policy=_GREEDY,
        fixed_quotas=quotas,
    )

    assert first == repeated
    counts = {category: 0 for category in TriageCategory}
    for item in first.categories:
        counts[item.category] = item.transported + item.unserved
    assert counts == {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }


def test_fixed_quota_run_once_rejects_inconsistent_total():
    quotas = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 1,
    }

    with pytest.raises(ValueError, match=r"total must equal spec\.casualties"):
        run_once(
            "balanced",
            ScenarioSpec(casualties=8),
            seed=51,
            policy=_GREEDY,
            fixed_quotas=quotas,
        )


def test_fixed_quota_hashes_are_canonical_and_configuration_sensitive():
    spec = ScenarioSpec(casualties=8)
    first = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }
    reordered = {
        TriageCategory.BLACK: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
    }
    different = {
        TriageCategory.RED: 3,
        TriageCategory.YELLOW: 1,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }

    assert spec_hash(spec, fixed_quotas=first) == spec_hash(
        spec, fixed_quotas=reordered
    )
    assert spec_hash(spec, fixed_quotas=first) != spec_hash(
        spec, fixed_quotas=different
    )


def test_historical_default_spec_hash_remains_unchanged():
    spec = ScenarioSpec(casualties=12)
    assert spec_hash(spec) == spec_hash(spec, fixed_quotas=None)


def test_fixed_quota_hash_includes_all_four_categories():
    spec = ScenarioSpec(casualties=8)
    quotas = normalize_fixed_quotas(
        spec,
        {
            TriageCategory.RED: 2,
            TriageCategory.YELLOW: 2,
            TriageCategory.GREEN: 2,
            TriageCategory.BLACK: 2,
        },
    )

    manifest = generation_manifest("balanced", spec, 51, fixed_quotas=quotas)

    assert set(manifest["generation"]["quotas"]) == {
        "RED",
        "YELLOW",
        "GREEN",
        "BLACK",
    }
    assert generation_manifest_json(manifest)


def test_invalid_fixed_quotas_cannot_produce_a_hash():
    spec = ScenarioSpec(casualties=8)
    invalid = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 1,
    }

    with pytest.raises(ValueError, match="missing supported categories"):
        spec_hash(spec, fixed_quotas=invalid)


def test_fixed_quota_run_once_ignores_mutation_after_return():
    spec = ScenarioSpec(casualties=8)
    caller = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }

    record = run_once(
        "balanced",
        spec,
        seed=52,
        policy=_GREEDY,
        fixed_quotas=caller,
    )
    original_hash = record.spec_hash

    caller[TriageCategory.RED] = 99

    repeated = run_once(
        "balanced",
        spec,
        seed=52,
        policy=_GREEDY,
        fixed_quotas={
            TriageCategory.RED: 2,
            TriageCategory.YELLOW: 2,
            TriageCategory.GREEN: 2,
            TriageCategory.BLACK: 2,
        },
    )

    assert record.spec_hash == repeated.spec_hash == original_hash


def test_fixed_quota_hash_generation_and_provenance_use_normalized_config():
    spec = ScenarioSpec(casualties=8)
    caller = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }
    config = normalize_fixed_quotas(spec, caller)

    caller[TriageCategory.RED] = 99

    assert spec_hash(spec, fixed_quotas=config) == spec_hash(
        spec,
        fixed_quotas={
            TriageCategory.RED: 2,
            TriageCategory.YELLOW: 2,
            TriageCategory.GREEN: 2,
            TriageCategory.BLACK: 2,
        },
    )
    manifest = generation_manifest("balanced", spec, 51, fixed_quotas=config)
    assert manifest["generation"]["quotas"]["RED"] == 2


def test_a_negative_horizon_is_rejected():
    with pytest.raises(ValueError, match="horizon"):
        RunRecord(SCHEMA_VERSION, "s", "h", 1, "p", 0, 0, 1.0, (), (), -1.0)
