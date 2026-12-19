# SOCS

The **S**olar **O**bservatories **C**ombined **S**earch (SOCS) is a command-line tool for finding solar observations across several observatories at once. Give it a date range and it tells you what was observed, by which instrument, where on the Sun, and in which spectral lines, with a link to the data.

> **Status:** early development. IRIS is the only source so far; HARPS, NEID, KPF and CHROTEL are planned. Web interface to come soon.

## Quick start

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/liampallett/socs && cd socs
uv sync

# Build the local index from the last 30 days of observations
uv run python src/runner.py --days 30

# Search it
uv run python src/search.py 2026-12-15 2026-12-16
```

```
start (UTC)          end (UTC)            source  type    observable                    url
2026-12-15 09:28:44  2026-12-15 10:33:47  iris    pointed C I 1354, C I 1356 +22        https://www.lmsal.com/solarsoft/irisa/data/level2_nrt/...
2026-12-15 11:05:41  2026-12-15 12:06:55  iris    pointed C I 1354, C I 1356 +22        https://www.lmsal.com/solarsoft/irisa/data/level2_nrt/...
2026-12-15 12:51:49  2026-12-15 13:47:23  iris    pointed C I 1354, C I 1356 +24        https://www.lmsal.com/solarsoft/irisa/data/level2_nrt/...
...
```

Search options:

| Option | Effect |
| --- | --- |
| `--source iris` | Only show results from one source. Repeat to include several. |
| `--include-calibration` | Include calibration observations, which are hidden by default. |

Dates are ISO 8601 (`2026-12-15` or `2026-12-15T09:30`) and are treated as UTC. An observation matches if it overlaps the range at all.

## Data sources

| Source | Instrument | Type | Status |
| --- | --- | --- | --- |
| IRIS | Interface Region Imaging Spectrograph | Pointed (spectra + slit-jaw images) | Done |
| HARPS (via DACE) | HARPS solar telescope | Sun-as-a-star | Planned |
| NEID | NEID solar feed | Sun-as-a-star | Planned |
| KPF (via KOA) | Keck Planet Finder solar feed | Sun-as-a-star | Planned |
| CHROTEL | Chromospheric Telescope | Full disk | Planned |

Each observation is stored with its instrument, start and end time, observation type, pointing and field of view (for pointed observations), spectral lines or channels, a data link, and the raw header from the source.

## How it works

```
scrapers/  ──►  Record  ──►  SQLite index  ──►  search CLI
(one per        (shared       (upsert, so       (date range,
 source)         model)        re-runs are       source and
                               safe)             calibration filters)
```

- **Scrapers** (`src/scrapers/`) each know how to talk to one archive and turn its metadata into `Record`s. They all share the `Scraper` interface in `base_model.py`.
- **The model** (`base_model.py`) is a set of frozen dataclasses that validate themselves: times must be timezone-aware UTC, end can't precede start, pointed observations need coordinates and full-disk ones mustn't have them.
- **Storage** (`storage.py`) upserts records into SQLite using SQLAlchemy Core and runs the overlap search.
- **The runner** (`runner.py`) harvests every scraper into the index and exits non-zero if any source failed, so it can run on a schedule.

Built with Python, httpx, SQLAlchemy and pytest.

## Engineering decisions

**A cached index rather than live queries.** Archives differ in speed, format and reliability, and none of them can be searched together. Harvesting metadata into one local index makes cross-archive search a single query. The trade-off is freshness: results are only as current as the last harvest.

**Recursive windowing for IRIS.** The Heliophysics Coverage Registry returns at most 400 results per query with no paging. The scraper searches in week-long windows and, when a window hits the cap, splits it in half and recurses down to a one-minute floor (the API's time precision). If a one-minute window still overflows, it logs a warning instead of silently dropping data.

**`eventId` as the IRIS identifier.** `iris_obsid` identifies an observing *programme* and is reused across many observations, so it can't be a key. The registry's `eventId` is unique per observation.

**Layered error handling.** Each layer handles a different kind of failure. Transient network and server errors are retried with exponential backoff. A single malformed event is logged and skipped without losing the rest of the batch. A failing source doesn't stop the others. Anything missed is caught up by the next scheduled run, because upserts make re-harvesting safe.

**SQLite with SQLAlchemy Core.** There's no server to run while the project is small. Moving to Postgres later should mostly mean changing the connection URL.

**Calibration as a flag, not a type.** Whether an observation is calibration and what kind of observation it is are separate questions, so they're separate fields. Calibration runs are kept but hidden from search by default.

**Raw headers stored alongside parsed fields.** Every record keeps the source's full metadata as JSON, so new fields can be pulled out later without harvesting again.

## Project structure

```
.
├── scripts/
│   └── save_iris_sample.py     # save live HCR responses as test fixtures
├── src/
│   ├── base_model.py           # Record, FOV, PointingCoords, Scraper interface
│   ├── runner.py               # harvest all sources into the index
│   ├── search.py               # search CLI
│   ├── storage.py              # schema, upsert and search
│   └── scrapers/
│       └── iris.py             # IRIS via the Heliophysics Coverage Registry
└── tests/
    ├── fixtures/               # recorded HCR responses
    ├── test_base_model.py
    ├── test_iris.py
    └── test_storage.py
```

Run the tests with `uv run pytest`.

## Roadmap

- Add the remaining sources: HARPS, NEID, KPF, CHROTEL, then CHASE and SST.
- A web interface with date-range search and a solar-disk view showing each observation's field of view.
- Previews for each observation, generated where the archive doesn't provide them.
- Scheduled harvesting (GitHub Actions) and a hosted index.
- Secondary search fields such as seeing and signal-to-noise.

## Licence and acknowledgements

MIT. See [LICENSE.md](LICENSE.md).

IRIS metadata comes from the [Heliophysics Coverage Registry](https://www.lmsal.com/hek/hcr) run by LMSAL. IRIS is a NASA Small Explorer mission developed and operated by LMSAL. Project developed with guidance from Dr Alex Pietrow (AIP Potsdam).
