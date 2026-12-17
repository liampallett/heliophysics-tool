"""Local index of observations, stored through SQLAlchemy Core.

This is the only module that talks to the database. Everything else goes
through its functions, so the backend can move from SQLite to Postgres by
changing the connection URL.
"""

from pathlib import Path

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Engine,
    Float,
    MetaData,
    PrimaryKeyConstraint,
    String,
    Table,
    create_engine,
    inspect,
)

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


if __name__ == "__main__":
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    engine = init_db(f"sqlite:///{DB_PATH}")

    print(f"{inspect(engine).get_table_names()}")
    print(f"{inspect(engine).get_columns('observations')}")
