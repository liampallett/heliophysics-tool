import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from base_model import ObservationType, Record
from scrapers.iris import _to_record

FIXTURE = Path(__file__).parent / "fixtures" / "iris_sample.json"
EVENTS = json.loads(FIXTURE.read_text())["Events"]


def _event_by_key(key: int) -> dict:
    return next(e for e in EVENTS if e["eventKey"] == key)


@pytest.fixture
def record() -> Record:
    return _to_record(_event_by_key(7786861))


# --- every event in the sample converts ------------------------------------


def test_fixture_is_not_empty():
    assert len(EVENTS) == 12


@pytest.mark.parametrize("event", EVENTS, ids=lambda e: str(e["eventKey"]))
def test_every_event_converts(event):
    assert isinstance(_to_record(event), Record)


def test_ids_are_unique():
    ids = [_to_record(e).source_observation_id for e in EVENTS]
    assert len(ids) == len(set(ids))


# --- one known event, field by field -----------------------------------------


def test_identity_fields(record):
    assert record.source == "iris"
    assert record.instrument == "IRIS"
    assert record.observation_type is ObservationType.POINTED
    assert record.source_observation_id.startswith("ivo://")


def test_times(record):
    assert record.start_time == datetime(2015, 12, 2, 7, 6, 33, tzinfo=UTC)
    assert record.end_time == datetime(2015, 12, 2, 7, 58, 4, tzinfo=UTC)


def test_times_are_utc(record):
    assert record.start_time.utcoffset() == timedelta(0)
    assert record.end_time.utcoffset() == timedelta(0)


def test_pointing(record):
    assert record.pointing_coords is not None
    assert record.pointing_coords.x_arcsec == pytest.approx(708.75, abs=0.01)
    assert record.pointing_coords.y_arcsec == pytest.approx(174.30, abs=0.01)


def test_fov(record):
    assert record.fov is not None
    assert record.fov.width_arcsec == pytest.approx(232.72, abs=0.01)
    assert record.fov.height_arcsec == pytest.approx(129.42, abs=0.01)


def test_observable_contains_known_line(record):
    assert "Mg II k 2796" in record.observable


def test_observable_items_are_clean(record):
    for item in record.observable:
        assert item, "empty item in observable"
        assert item == item.strip(), f"untrimmed whitespace in {item!r}"
        assert "'" not in item, f"stray quote in {item!r}"


def test_data_link(record):
    assert record.data_link.startswith("https://www.lmsal.com/solarsoft/irisa/")


def test_raw_header_is_whole_event(record):
    assert record.raw_header == _event_by_key(7786861)
