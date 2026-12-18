import argparse
import logging
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine

from base_model import Scraper
from scrapers.iris import IrisScraper
from storage import DB_PATH, init_db, upsert_records

SCRAPERS: list[Scraper] = [IrisScraper()]

log = logging.getLogger(__name__)


def run(engine: Engine, since: datetime) -> dict[str, int]:
    results_dict = {}

    for scraper in SCRAPERS:
        try:
            records = scraper.harvest(since)
            num_upserted = upsert_records(engine, records)
            results_dict[scraper.name] = num_upserted
            log.info("%s: wrote %d records", scraper.name, num_upserted)
        except Exception:
            log.exception("%s failed", scraper.name)

    return results_dict


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Harvest solar observations into a local index."
    )
    parser.add_argument("--days", type=int, default=7, help="how far back to harvest")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    eng = init_db(f"sqlite:///{DB_PATH}")

    since = datetime.now(UTC) - timedelta(days=args.days)
    results = run(eng, since)

    total_written = sum(results.values())
    total_sources_succeeded = len(results)
    total_sources_attempted = len(SCRAPERS)

    log.info(
        "done: %d records from %d/%d sources",
        total_written,
        total_sources_succeeded,
        total_sources_attempted,
    )

    if total_sources_attempted > total_sources_succeeded:
        sys.exit(1)
