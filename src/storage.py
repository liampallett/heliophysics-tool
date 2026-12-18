"""Local index of observations, stored through SQLAlchemy Core.

This is the only module that talks to the database. Everything else goes
through its functions, so the backend can move from SQLite to Postgres by
changing the connection URL.
"""

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Engine,
    Float,
    MetaData,
    PrimaryKeyConstraint,
    RowMapping,
    String,
    Table,
    create_engine,
    select,
)
from sqlalchemy.dialects.sqlite import insert

from base_model import FOV, ObservationType, PointingCoords, Record

ROOT_PATH = Path(__file__).resolve().parents[1]
DB_PATH = ROOT_PATH / "data" / "observations.db"

METADATA = MetaData()
OBSERVATIONS_TABLE = Table(
    "observations",
    METADATA,
    Column("source", String, nullable=False),
    Column("source_observation_id", String, nullable=False),
    Column("instrument", String, nullable=False),
    Column("start_time", DateTime(timezone=True), nullable=False),
    Column("end_time", DateTime(timezone=True), nullable=False),
    Column("observation_type", String, nullable=False),
    Column("pointing_x_arcsec", Float, nullable=True),
    Column("pointing_y_arcsec", Float, nullable=True),
    Column("fov_width_arcsec", Float, nullable=True),
    Column("fov_height_arcsec", Float, nullable=True),
    Column("observable", JSON, nullable=False),
    Column("is_calibration", Boolean, nullable=False),
    Column("data_link", String, nullable=False),
    Column("raw_header", JSON, nullable=False),
    PrimaryKeyConstraint("source", "source_observation_id"),
)


def init_db(url: str) -> Engine:
    """Connect to a database and create any missing tables.

    Safe to call repeatedly: existing tables are left untouched, including
    their schema.

    Args:
        url: SQLAlchemy connection URL, e.g. ``"sqlite:///data/observations.db"``
            or ``"sqlite://"`` for an in-memory database.

    Returns:
        An engine connected to the database.
    """
    engine = create_engine(url)
    METADATA.create_all(engine)
    return engine


def _record_to_row(record: Record) -> dict:
    """Flatten a Record into a dict with one key per table column.

    Nested objects are split into their columns, and the observation type
    is stored as its string value.

    Args:
        record: The record to convert.

    Returns:
        A row dict ready to insert into ``OBSERVATIONS_TABLE``.
    """
    pointing_coords = record.pointing_coords
    fov = record.fov

    return {
        "source": record.source,
        "source_observation_id": record.source_observation_id,
        "instrument": record.instrument,
        "start_time": record.start_time,
        "end_time": record.end_time,
        "observation_type": record.observation_type.value,
        "pointing_x_arcsec": pointing_coords.x_arcsec if pointing_coords else None,
        "pointing_y_arcsec": pointing_coords.y_arcsec if pointing_coords else None,
        "fov_width_arcsec": fov.width_arcsec if fov else None,
        "fov_height_arcsec": fov.height_arcsec if fov else None,
        "observable": record.observable,
        "is_calibration": record.is_calibration,
        "data_link": record.data_link,
        "raw_header": record.raw_header,
    }


def _row_to_record(row: RowMapping) -> Record:
    """Rebuild a validated Record from a database row.

    The inverse of ``_record_to_row``. SQLite returns naive datetimes, so
    both times are re-stamped as UTC.

    Args:
        row: One row from ``OBSERVATIONS_TABLE``, as a mapping.

    Returns:
        The record the row was written from.

    Raises:
        ValueError: If the stored values fail Record validation.
    """
    x, y = row["pointing_x_arcsec"], row["pointing_y_arcsec"]
    pointing_coords = PointingCoords(x, y) if x is not None else None

    width, height = row["fov_width_arcsec"], row["fov_height_arcsec"]
    fov = FOV(width, height) if width is not None else None

    return Record(
        source=row["source"],
        source_observation_id=row["source_observation_id"],
        instrument=row["instrument"],
        start_time=row["start_time"].replace(tzinfo=UTC),
        end_time=row["end_time"].replace(tzinfo=UTC),
        observation_type=ObservationType(row["observation_type"]),
        pointing_coords=pointing_coords,
        fov=fov,
        observable=row["observable"],
        is_calibration=row["is_calibration"],
        data_link=row["data_link"],
        raw_header=row["raw_header"],
    )


def upsert_records(engine: Engine, records: list[Record]) -> int:
    """Insert records, updating any that already exist.

    A record matching an existing row on ``(source, source_observation_id)``
    overwrites every other column, so corrections from an archive flow
    through and re-running a harvest never creates duplicates. All records
    are written in a single transaction.

    Args:
        engine: Engine connected to the database.
        records: Records to write. May be empty.

    Returns:
        The number of records written.
    """
    if len(records) == 0:
        return 0

    stmt = insert(OBSERVATIONS_TABLE)
    stmt = stmt.on_conflict_do_update(
        index_elements=["source", "source_observation_id"],
        set_={
            c.name: stmt.excluded[c.name]
            for c in OBSERVATIONS_TABLE.columns
            if not c.primary_key
        },
    )

    with engine.begin() as conn:
        conn.execute(stmt, [_record_to_row(record) for record in records])

    return len(records)


def search(
    engine: Engine,
    start: datetime,
    end: datetime,
    sources: list[str] | None = None,
    include_calibration: bool = False,
) -> list[Record]:
    """Find every observation that overlaps a time range.

    An observation matches if it starts before ``end`` and ends after
    ``start``, so ones that begin earlier or run later are included.
    Calibration observations are excluded unless asked for.

    Args:
        engine: Engine connected to the database.
        start: Start of the search range, as a UTC datetime.
        end: End of the search range, as a UTC datetime.
        sources: Only return records from these sources. ``None`` means all.
        include_calibration: Also return observations flagged as calibration.

    Returns:
        Matching records, ordered by start time.
    """
    query = select(OBSERVATIONS_TABLE).where(
        OBSERVATIONS_TABLE.c.start_time <= end, OBSERVATIONS_TABLE.c.end_time >= start
    )
    if sources is not None:
        query = query.where(OBSERVATIONS_TABLE.c.source.in_(sources))
    if not include_calibration:
        query = query.where(OBSERVATIONS_TABLE.c.is_calibration.is_(False))
    query = query.order_by(OBSERVATIONS_TABLE.c.start_time)

    with engine.connect() as conn:
        rows = conn.execute(query).mappings().all()
        return [_row_to_record(row) for row in rows]
