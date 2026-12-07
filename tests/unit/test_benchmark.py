import dataclasses
import json

from ai_intelligence_lab.allocation.greedy import greedy_allocate
from ai_intelligence_lab.allocation.optimal import optimal_allocate
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash, to_json_dict
from ai_intelligence_lab.fairtriage.benchmark.runner import (
    Experiment,
    run_experiment,
    run_once,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec
from ai_intelligence_lab.fairtriage.transport.priority import fifo

# 6 casualties, 2 hospitals with 1 bed each: real scarcity (2 beds for 6).
_SCARCE = ScenarioSpec(
    casualties=6,
    hospitals=2,
    beds_per_hospital=1,
    ambulances=2,
    junctions=4,
    extra_roads=0,
)
_GREEDY = Policy("greedy", greedy_allocate)
_OPTIMAL = Policy("optimal", optimal_allocate)
_GREEDY_FIFO = Policy("greedy_fifo", greedy_allocate, priority=fifo)


def test_run_once_is_deterministic():
    first = run_once("scarce", _SCARCE, seed=1, policy=_GREEDY)
    second = run_once("scarce", _SCARCE, seed=1, policy=_GREEDY)
    assert first == second


def test_served_and_unserved_cover_every_casualty():
    record = run_once("scarce", _SCARCE, seed=1, policy=_GREEDY)
    assert record.served + record.unserved_total == _SCARCE.casualties


def test_spec_hash_is_stable_and_distinguishes_specs():
    other = ScenarioSpec(
        casualties=6,
        hospitals=2,
        beds_per_hospital=2,
        ambulances=2,
        junctions=4,
        extra_roads=0,
    )
    assert spec_hash(_SCARCE) == spec_hash(_SCARCE)
    assert spec_hash(_SCARCE) != spec_hash(other)


_BASE = ScenarioSpec(special_hospitals=1, special_need_share=0.25)
# One valid change per ScenarioSpec field. A new field must be added here.
_CHANGES = {
    "casualties": 13,
    "hospitals": 4,
    "beds_per_hospital": 5,
    "ambulances": 4,
    "junctions": 13,
    "extra_roads": 5,
    "report_window": 21.0,
    "special_hospitals": 2,
    "special_need_share": 0.5,
    "stay_minutes": 60.0,
    "category_weights": tuple(
        (category, 2.0 if category is TriageCategory.RED else 1.0)
        for category in TriageCategory
    ),
}


def test_every_spec_field_changes_the_hash():
    names = {field.name for field in dataclasses.fields(ScenarioSpec)}
    assert set(_CHANGES) == names, "a new ScenarioSpec field needs a case here"
    for name, value in _CHANGES.items():
        changed = dataclasses.replace(_BASE, **{name: value})
        assert spec_hash(changed) != spec_hash(_BASE), name


def test_record_is_json_serializable():
    record = run_once("scarce", _SCARCE, seed=1, policy=_GREEDY)
    encoded = json.dumps(to_json_dict(record))
    decoded = json.loads(encoded)
    assert decoded["spec_name"] == "scarce"
    assert decoded["policy_name"] == "greedy"
    assert isinstance(decoded["categories"], list)


def test_run_experiment_covers_every_combination():
    experiment = Experiment(
        specs={"scarce": _SCARCE},
        seeds=(1, 2, 3),
        policies={"greedy": _GREEDY, "optimal": _OPTIMAL},
    )
    records = run_experiment(experiment)
    assert len(records) == 1 * 3 * 2
    seen = {(r.spec_name, r.seed, r.policy_name) for r in records}
    assert seen == {
        ("scarce", seed, policy)
        for seed in (1, 2, 3)
        for policy in ("greedy", "optimal")
    }


def test_experiment_rejects_empty_inputs():
    import pytest

    with pytest.raises(ValueError, match="spec"):
        Experiment(specs={}, seeds=(1,), policies={"greedy": _GREEDY})


def test_a_policy_with_fifo_is_named_and_hashed_like_any_other():
    fifo_record = run_once("scarce", _SCARCE, seed=1, policy=_GREEDY_FIFO)
    triage_record = run_once("scarce", _SCARCE, seed=1, policy=_GREEDY)
    assert fifo_record.policy_name == "greedy_fifo"
    assert fifo_record.spec_hash == triage_record.spec_hash


def test_fifo_serves_as_many_as_triage_but_gives_beds_to_other_categories():
    # Everyone is reported at minute 0, so triage has a real choice to make.
    spec = dataclasses.replace(_SCARCE, report_window=0.0)

    def black(record):
        return sum(
            item.transported
            for item in record.categories
            if item.category is TriageCategory.BLACK
        )

    fifo_black = 0
    for seed in range(20):
        triage = run_once("scarce_w0", spec, seed=seed, policy=_GREEDY)
        first_come = run_once("scarce_w0", spec, seed=seed, policy=_GREEDY_FIFO)
        assert first_come.served == triage.served, seed
        assert black(triage) == 0, seed
        fifo_black += black(first_come)
    assert fifo_black > 0
