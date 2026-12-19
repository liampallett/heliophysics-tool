import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from base_model import ObservationType, Record
from scrapers import iris
from scrapers.iris import _observable, _to_record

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


def test_fetch_complete_stops_at_floor(monkeypatch, caplog):
    calls = []

    def always_full(client, start, stop):
        calls.append((start, stop))
        return [{}] * iris.EVENT_LIMIT

    monkeypatch.setattr(iris, "_fetch_window", always_full)
    events = iris._fetch_complete(None, T0, T0 + iris.MIN_WINDOW)

    assert len(calls) == 1
    assert len(events) == iris.EVENT_LIMIT
    assert "may be incomplete" in caplog.text


def test_harvest_deduplicates_across_windows(monkeypatch):
    monkeypatch.setattr(iris.time, "sleep", lambda seconds: None)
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


# --- calibration flag ---------------------------------------------------------


def test_science_observations_are_not_calibration():
    assert not any(_to_record(e).is_calibration for e in EVENTS)


def test_calib_title_sets_calibration_flag():
    event = {**_event_by_key(7786861), "obsTitle": "Calib 14: Wobble (zero roll)"}
    assert _to_record(event).is_calibration is True


def test_missing_title_is_not_calibration():
    event = {k: v for k, v in _event_by_key(7786861).items() if k != "obsTitle"}
    assert _to_record(event).is_calibration is False


# --- observable: spectral windows + slit-jaw channels -------------------------

CALIBRATION_FIXTURE = (
    Path(__file__).parent / "fixtures" / "iris_calibration_sample.json"
)
RECENT_EVENTS = json.loads(CALIBRATION_FIXTURE.read_text())["Events"]


def _recent_by_key(key: int) -> dict:
    return next(e for e in RECENT_EVENTS if e["eventKey"] == key)


def test_observable_has_windows_then_channels():
    observable = _observable(_event_by_key(7786861))
    assert observable[0] == "C I 1354"
    assert "Mg II k 2796" in observable
    assert observable[-4:] == ["1400", "2796", "1330", "2832"]


def test_observable_skips_raster_group():
    assert "Raster" not in _observable(_event_by_key(7786861))


def test_observable_has_no_duplicates():
    for event in EVENTS + RECENT_EVENTS:
        observable = _observable(event)
        assert len(observable) == len(set(observable)), event["eventKey"]


def test_deconvolved_groups_collapse_into_one_channel():
    # 8191970 has both 2832 and 2832_deconvolved, 2796 and 2796_deconvolved
    observable = _observable(_recent_by_key(8191970))
    assert observable.count("2832") == 1
    assert observable.count("2796") == 1


@pytest.mark.parametrize("key", [8205788, 8205823])
def test_calibration_without_spectral_windows(key):
    event = _recent_by_key(key)
    assert "spectral_window_names" not in event
    assert _observable(event) == ["2832"]


@pytest.mark.parametrize("event", RECENT_EVENTS, ids=lambda e: str(e["eventKey"]))
def test_recent_events_convert(event):
    assert isinstance(_to_record(event), Record)


@pytest.mark.parametrize("key", [8205788, 8205823])
def test_real_calibration_events_are_flagged(key):
    assert _to_record(_recent_by_key(key)).is_calibration is True


def test_observable_trims_and_drops_empty_windows():
    event = {"spectral_window_names": "' A , B ,, ,'", "groups": []}
    assert _observable(event) == ["A", "B"]


def test_observable_without_groups():
    event = {"spectral_window_names": "'A,B'"}
    assert _observable(event) == ["A", "B"]


def test_observable_with_nothing_is_empty():
    assert _observable({}) == []


# --- retries (no network, no real sleeping) -----------------------------------

OK_PAYLOAD = {"Events": [{"a": 1}], "Correlations": [], "Error": ""}


class _ScriptedClient:
    """Fake client that plays back one outcome per call.

    Each outcome is an exception to raise, or ``(status_code, payload)``.
    """

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def get(self, url, params=None, **kwargs):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        status, payload = outcome
        return httpx.Response(status, json=payload, request=httpx.Request("GET", url))


@pytest.fixture
def sleeps(monkeypatch):
    """Replace time.sleep in the iris module and record each delay."""
    recorded = []
    monkeypatch.setattr(iris.time, "sleep", recorded.append)
    return recorded


def _dropped() -> httpx.RemoteProtocolError:
    return httpx.RemoteProtocolError("Server disconnected without sending a response.")


def test_retries_dropped_connection_then_succeeds(sleeps):
    client = _ScriptedClient(_dropped(), (200, OK_PAYLOAD))
    assert iris._fetch_window(client, T0, T0 + timedelta(days=1)) == [{"a": 1}]
    assert client.calls == 2
    assert sleeps == [iris.RETRY_DELAY]


def test_backoff_doubles_each_attempt(sleeps):
    client = _ScriptedClient(_dropped(), _dropped(), _dropped(), (200, OK_PAYLOAD))
    iris._fetch_window(client, T0, T0 + timedelta(days=1))
    d = iris.RETRY_DELAY
    assert sleeps == [d, 2 * d, 4 * d]


def test_gives_up_after_max_attempts(sleeps):
    client = _ScriptedClient(*[_dropped() for _ in range(iris.MAX_ATTEMPTS)])
    with pytest.raises(httpx.RemoteProtocolError):
        iris._fetch_window(client, T0, T0 + timedelta(days=1))
    assert client.calls == iris.MAX_ATTEMPTS
    assert len(sleeps) == iris.MAX_ATTEMPTS - 1


def test_retries_server_error_then_succeeds(sleeps):
    client = _ScriptedClient((503, {}), (200, OK_PAYLOAD))
    assert iris._fetch_window(client, T0, T0 + timedelta(days=1)) == [{"a": 1}]
    assert client.calls == 2


def test_does_not_retry_client_error(sleeps):
    client = _ScriptedClient((400, {}))
    with pytest.raises(httpx.HTTPStatusError):
        iris._fetch_window(client, T0, T0 + timedelta(days=1))
    assert client.calls == 1
    assert sleeps == []


def test_does_not_retry_hcr_error(sleeps):
    client = _ScriptedClient((200, {"Events": [], "Correlations": [], "Error": "bad"}))
    with pytest.raises(iris.HCRError):
        iris._fetch_window(client, T0, T0 + timedelta(days=1))
    assert client.calls == 1
    assert sleeps == []


def test_retry_is_logged(sleeps, caplog):
    client = _ScriptedClient(_dropped(), (200, OK_PAYLOAD))
    iris._fetch_window(client, T0, T0 + timedelta(days=1))
    assert f"attempt 1/{iris.MAX_ATTEMPTS} failed" in caplog.text


# --- skipping bad events in harvest ---------------------------------------------


def test_harvest_skips_bad_event_and_keeps_good(monkeypatch, sleeps, caplog):
    caplog.set_level(logging.INFO)
    good = _event_by_key(7786861)
    broken = {k: v for k, v in good.items() if k != "xCen"} | {"eventId": "broken-1"}

    monkeypatch.setattr(
        iris, "_fetch_window", lambda client, start, stop: [broken, good]
    )
    records = iris.IrisScraper().harvest(datetime.now(UTC) - timedelta(days=1))

    assert [r.source_observation_id for r in records] == [good["eventId"]]
    assert "skipping broken-1" in caplog.text
    assert "skipped 1 events" in caplog.text


def test_harvest_skips_event_without_id(monkeypatch, sleeps, caplog):
    monkeypatch.setattr(iris, "_fetch_window", lambda client, start, stop: [{}])
    records = iris.IrisScraper().harvest(datetime.now(UTC) - timedelta(days=1))

    assert records == []
    assert "skipping <no id>" in caplog.text


def test_harvest_does_not_swallow_code_errors(monkeypatch, sleeps):
    def broken_mapping(event):
        raise AttributeError("a bug in our code, not bad data")

    monkeypatch.setattr(iris, "_fetch_window", lambda client, start, stop: [{}])
    monkeypatch.setattr(iris, "_to_record", broken_mapping)
    with pytest.raises(AttributeError):
        iris.IrisScraper().harvest(datetime.now(UTC) - timedelta(days=1))


def test_harvest_pauses_between_windows(monkeypatch, sleeps):
    monkeypatch.setattr(iris, "_fetch_window", lambda client, start, stop: [])
    iris.IrisScraper().harvest(datetime.now(UTC) - timedelta(days=21))
    assert sleeps and all(s == iris.WINDOW_PAUSE for s in sleeps)
