import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from base_model import ObservationType, Record
from scrapers import iris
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


# --- fetching, splitting and harvesting (no network) -------------------------


T0 = datetime(2026, 1, 1, tzinfo=UTC)


class _FakeResponse:
    def __init__(self, payload: dict):
        self._payload = payload

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict:
        return self._payload


class _FakeClient:
    def __init__(self, payload: dict):
        self.payload = payload
        self.params = None

    def get(self, url, params=None, **kwargs):
        self.params = params
        return _FakeResponse(self.payload)


def test_fetch_window_returns_events_and_sends_query():
    client = _FakeClient({"Events": [{"a": 1}], "Correlations": [], "Error": ""})
    events = iris._fetch_window(client, T0, T0 + timedelta(days=1))
    assert events == [{"a": 1}]
    assert client.params["cmd"] == "search-events-corr"
    assert client.params["startTime"] == "2026-01-01T00:00"
    assert client.params["stopTime"] == "2026-01-02T00:00"


def test_fetch_window_raises_on_hcr_error():
    client = _FakeClient({"Events": [], "Correlations": [], "Error": "bad query"})
    with pytest.raises(iris.HCRError, match="bad query"):
        iris._fetch_window(client, T0, T0 + timedelta(days=1))


def test_windows_cover_span_and_clip_last():
    windows = list(iris._windows(T0, T0 + timedelta(days=10), timedelta(days=7)))
    assert windows == [
        (T0, T0 + timedelta(days=7)),
        (T0 + timedelta(days=7), T0 + timedelta(days=10)),
    ]


def test_fetch_complete_splits_full_window(monkeypatch):
    calls = []

    def fake_fetch(client, start, stop):
        calls.append((start, stop))
        return [{}] * (iris.EVENT_LIMIT if len(calls) == 1 else 10)

    monkeypatch.setattr(iris, "_fetch_window", fake_fetch)
    stop = T0 + timedelta(days=2)
    events = iris._fetch_complete(None, T0, stop)

    mid = T0 + timedelta(days=1)
    assert calls == [(T0, stop), (T0, mid), (mid, stop)]
    assert len(events) == 20


def test_fetch_complete_stops_at_floor(monkeypatch, capsys):
    calls = []

    def always_full(client, start, stop):
        calls.append((start, stop))
        return [{}] * iris.EVENT_LIMIT

    monkeypatch.setattr(iris, "_fetch_window", always_full)
    events = iris._fetch_complete(None, T0, T0 + iris.MIN_WINDOW)

    assert len(calls) == 1
    assert len(events) == iris.EVENT_LIMIT
    assert "may be incomplete" in capsys.readouterr().out


def test_harvest_deduplicates_across_windows(monkeypatch):
    event = _event_by_key(7786861)
    calls = []

    def same_event_every_time(client, start, stop):
        calls.append((start, stop))
        return [event]

    monkeypatch.setattr(iris, "_fetch_window", same_event_every_time)
    records = iris.IrisScraper().harvest(datetime.now(UTC) - timedelta(days=21))

    assert len(calls) >= 3
    assert len(records) == 1
    assert records[0].source_observation_id == event["eventId"]
