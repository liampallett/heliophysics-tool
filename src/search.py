import argparse
import sys
from datetime import UTC, datetime

from base_model import Record
from storage import DB_PATH, init_db, search

COLUMNS = [
    ("start (UTC)", 21),
    ("end (UTC)", 21),
    ("source", 8),
    ("type", 8),
    ("observable", 30),
    ("url", 20),
]


def _format_row(cells: list[str]) -> str:
    widths = [width for _, width in COLUMNS]
    return "".join(f"{cell:<{w}}" for cell, w in zip(cells, widths))


def _short(observable: list[str], n: int = 2) -> str:
    result = ", ".join(observable[:n])
    if len(observable) > n:
        result += f" +{len(observable) - n}"
    return result


def _record_to_cells(record: Record) -> list[str]:
    return [
        f"{record.start_time:%Y-%m-%d %H:%M:%S}",
        f"{record.end_time:%Y-%m-%d %H:%M:%S}",
        record.source,
        f"{record.observation_type.value}",
        _short(record.observable),
        record.data_link,
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Search over solar observations from the local index."
    )

    parser.add_argument("start")
    parser.add_argument("end")
    parser.add_argument("--source", action="append")
    parser.add_argument("--include-calibration", action="store_true")

    args = parser.parse_args()

    start = datetime.fromisoformat(args.start).replace(tzinfo=UTC)
    end = datetime.fromisoformat(args.end).replace(tzinfo=UTC)

    if not DB_PATH.exists():
        print(
            "Database does not yet exist. Run python src/runner.py first to populate the local cache."
        )
        sys.exit(0)

    engine = init_db(f"sqlite:///{DB_PATH}")
    records = search(
        engine,
        start,
        end,
        sources=args.source,
        include_calibration=args.include_calibration,
    )

    if not records:
        print(f"No observations between {start} and {end}")
        sys.exit(0)

    print(_format_row([name for name, _ in COLUMNS]))
    for record in records:
        print(_format_row(_record_to_cells(record)))
    print(f"{len(records)} observation(s)")
