"""Scraper for IRIS observations from LMSAL's Heliophysics Coverage Registry.

The HCR caps full searches at 400 results and has no paging, so the
harvest walks the time range in fixed windows and recursively splits any
window that comes back full.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx

from base_model import FOV, ObservationType, PointingCoords, Record, Scraper

HCR_URL = "https://www.lmsal.com/hek/hcr"
EVENT_LIMIT = 400
MIN_WINDOW = timedelta(minutes=1)
WINDOW_STEP = timedelta(days=7)


class HCRError(Exception):
    """The HCR returned an error in its response body."""


def _fetch_window(client: httpx.Client, start: datetime, stop: datetime) -> list[dict]:
    """Run one HCR search for IRIS observations overlapping a time window.

    Args:
        client: Open HTTP client to send the request with.
        start: Start of the window, in UTC. Sent to the minute.
        stop: End of the window, in UTC. Sent to the minute.

    Returns:
        The raw event dicts from the response's ``Events`` list.

    Raises:
        httpx.HTTPStatusError: If the server returns a 4xx or 5xx status.
        HCRError: If the response body reports an error.
    """
    resp = client.get(
        HCR_URL,
        params={
            "cmd": "search-events-corr",
            "startTime": start.strftime("%Y-%m-%dT%H:%M"),
            "stopTime": stop.strftime("%Y-%m-%dT%H:%M"),
            "instrument": "IRIS",
            "outputformat": "json",
        },
    )  # httpx builds the query string
    resp.raise_for_status()  # raises on 4xx/5xx
    data = resp.json()

    if error := data["Error"]:
        raise HCRError(f"HCR error for {start} to {stop}: {error}")

    return data["Events"]


def _to_record(event: dict) -> Record:
    """Convert one raw HCR event into a validated Record.

    Args:
        event: A single event dict from the HCR response.

    Returns:
        The normalised record, with the whole event kept as its raw header.

    Raises:
        KeyError: If a required field is missing from the event.
        ValueError: If the mapped values fail Record validation.
    """
    return Record(
        source="iris",
        source_observation_id=event["eventId"],
        instrument=event["instrument"],
        start_time=datetime.fromisoformat(event["startTime"]).replace(tzinfo=UTC),
        end_time=datetime.fromisoformat(event["stopTime"]).replace(tzinfo=UTC),
        observation_type=ObservationType.POINTED,
        pointing_coords=PointingCoords(float(event["xCen"]), float(event["yCen"])),
        fov=FOV(float(event["xFov"]), float(event["yFov"])),
        observable=[
            s.strip() for s in event["spectral_window_names"].strip("'").split(",")
        ],
        data_link=event["parentUrl"],
        raw_header=event,
    )


def _windows(
    start: datetime, stop: datetime, step: timedelta
) -> Iterator[tuple[datetime, datetime]]:
    """Split a time range into consecutive windows.

    Args:
        start: Start of the range.
        stop: End of the range.
        step: Length of each window. The last window is clipped to ``stop``.

    Yields:
        ``(window_start, window_stop)`` pairs covering the whole range.
    """
    cur = start
    while cur < stop:
        yield cur, min(cur + step, stop)
        cur += step


def _fetch_complete(
    client: httpx.Client, start: datetime, stop: datetime
) -> list[dict]:
    """Fetch every event in a window, splitting it if the result cap is hit.

    A window returning ``EVENT_LIMIT`` events may be truncated, so it is
    halved and each half fetched recursively. Splitting stops at
    ``MIN_WINDOW``, the smallest window the minute-precision query can
    express, with a warning that results may be incomplete.

    Args:
        client: Open HTTP client to send requests with.
        start: Start of the window, in UTC.
        stop: End of the window, in UTC.

    Returns:
        Raw event dicts. Events spanning a split point can appear twice.
    """
    items = _fetch_window(client, start, stop)
    if len(items) < EVENT_LIMIT:
        return items
    if stop - start <= MIN_WINDOW:
        print(f"Window {start} through {stop} may be incomplete")
        return items
    mid = start + (stop - start) / 2
    return _fetch_complete(client, start, mid) + _fetch_complete(client, mid, stop)


class IrisScraper(Scraper):
    """Harvests IRIS observations from the HCR."""

    name = "iris"

    def harvest(self, since: datetime) -> list[Record]:
        """Fetch every IRIS observation from ``since`` until now.

        Args:
            since: Earliest time to harvest from, as a UTC datetime.

        Returns:
            Validated records, de-duplicated on ``source_observation_id``.
        """
        by_id: dict[str, Record] = {}
        until = datetime.now(UTC)

        with httpx.Client(timeout=30) as client:
            for start, stop in _windows(since, until, WINDOW_STEP):
                events = _fetch_complete(client, start, stop)
                records = [_to_record(event) for event in events]
                by_id.update(
                    {record.source_observation_id: record for record in records}
                )

        return list(by_id.values())


if __name__ == "__main__":
    records = IrisScraper().harvest(datetime.now(UTC) - timedelta(days=1))
    print(f"{len(records)} records")
