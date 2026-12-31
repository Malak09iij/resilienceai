import numpy as np
import pandas as pd
import pytest
from conftest import make_session

from resilienceai.faults import FAULTS, FaultSpec, inject

RAW = make_session("f", 5).raw


def spec(fault, intensity=0.5, seed=1, **kw):
    source = "auth" if fault == "source_outage" else None
    return FaultSpec(fault, intensity, 100, 200, seed, kw.pop("source", source))


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_same_seed_same_damage(fault):
    pd.testing.assert_frame_equal(inject(RAW, spec(fault)), inject(RAW, spec(fault)))


@pytest.mark.parametrize("fault", sorted(set(FAULTS) - {"source_outage"}))
def test_different_seed_different_damage(fault):
    assert not inject(RAW, spec(fault, seed=1)).equals(inject(RAW, spec(fault, seed=2)))


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_original_is_untouched_and_damage_stays_inside_the_period(fault):
    before = RAW.copy()
    damaged = inject(RAW, spec(fault))
    pd.testing.assert_frame_equal(RAW, before)

    def outside(f):
        f = f[~f["event_time"].between(100, 200, inclusive="left")]
        return f.sort_values("event_id").reset_index(drop=True)
    pd.testing.assert_frame_equal(outside(damaged), outside(RAW))


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_zero_intensity_changes_nothing(fault):
    a = inject(RAW, spec(fault, 0.0)).sort_values("event_id").reset_index(drop=True)
    b = RAW.sort_values("event_id").reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)


def test_intensity_controls_the_share_lost():
    inside = RAW["event_time"].between(100, 200, inclusive="left").sum()
    lost = len(RAW) - len(inject(RAW, spec("missing_records", 0.3)))
    assert np.isclose(lost / inside, 0.3, atol=0.06)


def test_delay_reorders_events():
    assert not inject(RAW, spec("delayed_events"))["event_time"].is_monotonic_increasing


def test_outage_silences_only_its_source():
    out = inject(RAW, spec("source_outage", 1.0))
    during = out[out["event_time"].between(100, 200, inclusive="left")]
    assert set(during["source"]) == {"gateway"}


@pytest.mark.parametrize("bad", [
    {"fault": "meteor"}, {"intensity": 1.5}, {"start": 50, "end": 50}, {"source": "dns"},
    {"fault": "source_outage"},
])
def test_invalid_specs_are_refused(bad):
    good = {"fault": "duplicates", "intensity": 0.5, "start": 0, "end": 10}
    with pytest.raises(ValueError):
        FaultSpec(**{**good, **bad})
