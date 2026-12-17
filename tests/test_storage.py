from datetime import UTC, datetime

import pytest
from sqlalchemy import insert, inspect, select

from storage import OBSERVATIONS_TABLE, init_db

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
