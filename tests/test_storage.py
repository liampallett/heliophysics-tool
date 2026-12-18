import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import insert, inspect, select

from base_model import ObservationType, PointingCoords, Record
from scrapers.iris import _to_record
from storage import OBSERVATIONS_TABLE, init_db, search, upsert_records

EXPECTED_COLUMNS = {
    # name: nullable
    "source": False,
    "source_observation_id": False,
    "instrument": False,
    "start_time": False,
    "end_time": False,
    "observation_type": False,
    "pointing_x_arcsec": True,
    "pointing_y_arcsec": True,
    "fov_width_arcsec": True,
    "fov_height_arcsec": True,
    "observable": False,
    "data_link": False,
    "raw_header": False,
    "is_calibration": False,
}


@pytest.fixture
def engine():
    return init_db("sqlite://")  # in-memory, fresh for every test


def _row(**overrides) -> dict:
    row = {
        "source": "iris",
        "source_observation_id": "ivo://test/1",
        "instrument": "IRIS",
        "start_time": datetime(2015, 12, 2, 7, 6, 33, tzinfo=UTC),
        "end_time": datetime(2015, 12, 2, 7, 58, 4, tzinfo=UTC),
        "observation_type": "pointed",
        "pointing_x_arcsec": 708.75,
        "pointing_y_arcsec": 174.30,
        "fov_width_arcsec": 232.72,
        "fov_height_arcsec": 129.42,
        "observable": ["Mg II k 2796", "C II 1335"],
        "data_link": "https://example.com/obs/1",
        "raw_header": {"eventKey": 7786861, "nested": {"a": [1, 2]}},
        "is_calibration": False,
    }
    row.update(overrides)
    return row


# --- schema ------------------------------------------------------------------


def test_creates_observations_table(engine):
    assert "observations" in inspect(engine).get_table_names()


def test_columns_and_nullability(engine):
    columns = {
        c["name"]: c["nullable"] for c in inspect(engine).get_columns("observations")
    }
    assert columns == EXPECTED_COLUMNS


def test_primary_key_is_source_and_id(engine):
    pk = inspect(engine).get_pk_constraint("observations")
    assert pk["constrained_columns"] == ["source", "source_observation_id"]


def test_init_db_is_safe_to_call_twice():
    init_db("sqlite://")
    init_db("sqlite://")  # must not raise "Table already defined"


# --- behaviour ---------------------------------------------------------------


def test_json_columns_round_trip(engine):
    with engine.begin() as conn:
        conn.execute(insert(OBSERVATIONS_TABLE), [_row()])
        stored = conn.execute(select(OBSERVATIONS_TABLE)).one()

    assert stored.observable == ["Mg II k 2796", "C II 1335"]
    assert stored.raw_header == {"eventKey": 7786861, "nested": {"a": [1, 2]}}


def test_nullable_pointing_and_fov_accept_none(engine):
    row = _row(
        source="chrotel",
        observation_type="disk",
        pointing_x_arcsec=None,
        pointing_y_arcsec=None,
        fov_width_arcsec=None,
        fov_height_arcsec=None,
    )
    with engine.begin() as conn:
        conn.execute(insert(OBSERVATIONS_TABLE), [row])
        stored = conn.execute(select(OBSERVATIONS_TABLE)).one()

    assert stored.pointing_x_arcsec is None
    assert stored.fov_width_arcsec is None


def test_duplicate_primary_key_is_rejected(engine):
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert(OBSERVATIONS_TABLE), [_row(), _row()])


def test_same_id_from_different_sources_is_allowed(engine):
    with engine.begin() as conn:
        conn.execute(insert(OBSERVATIONS_TABLE), [_row(), _row(source="kpf")])
        count = len(conn.execute(select(OBSERVATIONS_TABLE)).all())
    assert count == 2


def test_sqlite_returns_naive_datetimes(engine):
    """Documents the SQLite gotcha: timezone is lost on the way back out.

    Reading rows back into Records must re-stamp UTC.
    """
    with engine.begin() as conn:
        conn.execute(insert(OBSERVATIONS_TABLE), [_row()])
        stored = conn.execute(select(OBSERVATIONS_TABLE)).one()

    assert stored.start_time.tzinfo is None
    assert stored.start_time == datetime(2015, 12, 2, 7, 6, 33)


# --- upsert, search and round trip -------------------------------------------

FIXTURE = Path(__file__).parent / "fixtures" / "iris_sample.json"
IRIS_RECORDS = [_to_record(e) for e in json.loads(FIXTURE.read_text())["Events"]]
DAY_START = datetime(2015, 12, 2, tzinfo=UTC)
DAY_END = datetime(2015, 12, 3, tzinfo=UTC)


def _count(engine) -> int:
    with engine.connect() as conn:
        return len(conn.execute(select(OBSERVATIONS_TABLE)).all())


def test_upsert_empty_list_writes_nothing(engine):
    assert upsert_records(engine, []) == 0
    assert _count(engine) == 0


def test_upsert_returns_count(engine):
    assert upsert_records(engine, IRIS_RECORDS) == 12


def test_round_trip_iris_fixture(engine):
    upsert_records(engine, IRIS_RECORDS)
    found = search(engine, DAY_START, DAY_END)

    expected = sorted(IRIS_RECORDS, key=lambda r: r.start_time)
    assert found == expected


def test_reharvest_creates_no_duplicates(engine):
    upsert_records(engine, IRIS_RECORDS)
    upsert_records(engine, IRIS_RECORDS)
    assert _count(engine) == 12


def test_reharvest_updates_changed_values(engine):
    original = IRIS_RECORDS[0]
    upsert_records(engine, [original])
    corrected = replace(original, data_link="https://example.com/corrected")
    upsert_records(engine, [corrected])

    (found,) = search(engine, original.start_time, original.end_time)
    assert found.data_link == "https://example.com/corrected"


def test_returned_times_are_utc(engine):
    upsert_records(engine, IRIS_RECORDS)
    for record in search(engine, DAY_START, DAY_END):
        assert record.start_time.utcoffset() == timedelta(0)
        assert record.end_time.utcoffset() == timedelta(0)


def test_search_finds_partial_overlap(engine):
    # event 7786861 runs 07:06:33 to 07:58:04
    upsert_records(engine, IRIS_RECORDS)
    found = search(
        engine,
        datetime(2015, 12, 2, 7, 30, tzinfo=UTC),
        datetime(2015, 12, 2, 8, 0, tzinfo=UTC),
    )
    keys = {r.raw_header["eventKey"] for r in found}
    assert 7786861 in keys


def test_search_excludes_non_overlapping(engine):
    upsert_records(engine, IRIS_RECORDS)
    found = search(
        engine,
        datetime(2015, 12, 5, tzinfo=UTC),
        datetime(2015, 12, 6, tzinfo=UTC),
    )
    assert found == []


def test_search_results_ordered_by_start(engine):
    upsert_records(engine, IRIS_RECORDS)
    starts = [r.start_time for r in search(engine, DAY_START, DAY_END)]
    assert starts == sorted(starts)


def test_source_filter(engine):
    upsert_records(engine, IRIS_RECORDS)
    assert search(engine, DAY_START, DAY_END, sources=["kpf"]) == []
    assert len(search(engine, DAY_START, DAY_END, sources=["iris"])) == 12


def test_full_disk_record_round_trips(engine):
    record = Record(
        source="chrotel",
        source_observation_id="chrotel-1",
        instrument="CHROTEL",
        start_time=DAY_START,
        end_time=DAY_START + timedelta(minutes=1),
        observation_type=ObservationType.FULL_DISK,
        observable=["H-alpha"],
        data_link="https://example.com/chrotel/1",
        raw_header={},
    )
    upsert_records(engine, [record])
    assert search(engine, DAY_START, DAY_END) == [record]


def test_pointed_record_without_fov_round_trips(engine):
    record = Record(
        source="test",
        source_observation_id="pointed-no-fov",
        instrument="TEST",
        start_time=DAY_START,
        end_time=DAY_START + timedelta(minutes=1),
        observation_type=ObservationType.POINTED,
        observable=["X"],
        data_link="https://example.com/1",
        raw_header={},
        pointing_coords=PointingCoords(100.0, -50.0),
        fov=None,
    )
    upsert_records(engine, [record])
    assert search(engine, DAY_START, DAY_END) == [record]


# --- calibration flag ---------------------------------------------------------


def test_calibration_flag_round_trips(engine):
    upsert_records(engine, [replace(IRIS_RECORDS[0], is_calibration=True)])
    with engine.connect() as conn:
        stored = conn.execute(select(OBSERVATIONS_TABLE)).one()
    assert stored.is_calibration is True


def test_search_excludes_calibrations_by_default(engine):
    calibration = replace(IRIS_RECORDS[0], is_calibration=True)
    upsert_records(engine, [calibration, *IRIS_RECORDS[1:]])

    found = search(engine, DAY_START, DAY_END)
    ids = {r.source_observation_id for r in found}

    assert calibration.source_observation_id not in ids
    assert len(found) == 11


def test_search_can_include_calibrations(engine):
    calibration = replace(IRIS_RECORDS[0], is_calibration=True)
    upsert_records(engine, [calibration, *IRIS_RECORDS[1:]])

    found = search(engine, DAY_START, DAY_END, include_calibration=True)

    assert calibration in found
    assert len(found) == 12
