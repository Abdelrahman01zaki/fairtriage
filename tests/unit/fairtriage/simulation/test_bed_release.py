import pytest

from ai_intelligence_lab.fairtriage.domain.hospital import Hospital
from ai_intelligence_lab.fairtriage.simulation.state import WorldState


def _world():
    return WorldState.start((), (Hospital("H1", "J1", 1),))


def test_a_discharge_frees_the_bed_and_keeps_the_old_state():
    full = _world().with_admission("H1")

    after = full.with_discharge("H1")

    assert after.free_beds("H1") == 1
    assert full.free_beds("H1") == 0


def test_a_hospital_with_no_taken_bed_cannot_discharge():
    with pytest.raises(ValueError):
        _world().with_discharge("H1")
