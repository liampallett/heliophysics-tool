"""Scraper for IRIS observations from LMSAL's Heliophysics Coverage Registry.

The HCR caps full searches at 400 results and has no paging, so the
harvest walks the time range in fixed windows and recursively splits any
window that comes back full.
"""

import logging
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx

from base_model import FOV, ObservationType, PointingCoords, Record, Scraper

HCR_URL = "https://www.lmsal.com/hek/hcr"
EVENT_LIMIT = 400
MIN_WINDOW = timedelta(minutes=1)
WINDOW_STEP = timedelta(days=7)
MAX_ATTEMPTS = 5
RETRY_DELAY = 2
WINDOW_PAUSE = 1

log = logging.getLogger(__name__)


class HCRError(Exception):
    """The HCR returned an error in its response body."""


def _observable(event: dict) -> list[str]:
    """List everything an IRIS observation recorded.

    Combines the spectrograph's spectral windows with the slit-jaw
    wavelengths from the event's ``groups``. Either can be missing: the
    wobble calibrations, for example, have slit-jaw images only. The
    ``Raster`` group has no ``wave_string`` and is skipped, and repeats
    (such as ``2832`` and ``2832_deconvolved``) collapse into one entry.

    Args:
        event: A single event dict from the HCR response.

    Returns:
        Spectral windows then slit-jaw wavelengths, without duplicates,
        e.g. ``["C II 1335", "Mg II k 2796", "1400", "2832"]``.
    """
    windows = [
        spectral_window
        for window in event.get("spectral_window_names", "").strip("'").split(",")
        if (spectral_window := window.strip())
    ]
    channels = [
        wave for group in event.get("groups", []) if (wave := group.get("wave_string"))
    ]
    return list(dict.fromkeys(windows + channels))


def _fetch_window(client: httpx.Client, start: datetime, stop: datetime) -> list[dict]:
    """Run one HCR search for IRIS observations overlapping a time window.

    Transient failures (dropped connections, timeouts and 5xx responses) are
    retried up to ``MAX_ATTEMPTS`` times with exponential backoff, starting
    at ``RETRY_DELAY`` seconds. Client errors (4xx) and errors reported in
    the response body are not retried.

    Args:
        client: Open HTTP client to send the request with.
        start: Start of the window, in UTC. Sent to the minute.
        stop: End of the window, in UTC. Sent to the minute.

    Returns:
        The raw event dicts from the response's ``Events`` list.

    Raises:
        httpx.TransportError: If the request still fails after every attempt.
        httpx.HTTPStatusError: On a 4xx status, or a 5xx after every attempt.
        HCRError: If the response body reports an error.
    """
    for attempt in range(MAX_ATTEMPTS):
        try:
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

        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            is_client_error = (
                isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code < 500
            )
            if is_client_error or attempt == MAX_ATTEMPTS - 1:
                raise

            delay = RETRY_DELAY * 2**attempt
            log.warning(
                "iris: attempt %d/%d failed for %s to %s, retrying in %ss",
                attempt + 1,
                MAX_ATTEMPTS,
                start,
                stop,
                delay,
            )
            time.sleep(delay)  # 2s, 4s, 8s...


def _to_record(event: dict) -> Record:
    """Convert one raw HCR event into a validated Record.

    The calibration flag is a heuristic: an event counts as calibration when
    its ``obsTitle`` starts with ``"Calib"``. To be confirmed with Alex.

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
        observable=_observable(event),
        is_calibration=(event.get("obsTitle") or "").startswith("Calib"),  #  heuristic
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
        log.warning("Window %s through %s may be incomplete", start, stop)
        return items
    mid = start + (stop - start) / 2
    return _fetch_complete(client, start, mid) + _fetch_complete(client, mid, stop)


class IrisScraper(Scraper):
    """Harvests IRIS observations from the HCR."""

    name = "iris"

    def harvest(self, since: datetime) -> list[Record]:
        """Fetch every IRIS observation from ``since`` until now.

        Windows are fetched one at a time with a ``WINDOW_PAUSE`` between
        them, to go easy on LMSAL's server. An event that cannot be turned
        into a valid Record (missing fields or failed validation) is logged
        and skipped, so one bad event never loses the rest of the harvest.

        Args:
            since: Earliest time to harvest from, as a UTC datetime.

        Returns:
            Validated records, de-duplicated on ``source_observation_id``.
        """
        by_id: dict[str, Record] = {}
        until = datetime.now(UTC)
        skipped = 0

        with httpx.Client(timeout=30) as client:
            for start, stop in _windows(since, until, WINDOW_STEP):
                events = _fetch_complete(client, start, stop)

                for event in events:
                    try:
                        record = _to_record(event)
                    except (KeyError, ValueError, TypeError):
                        log.warning(
                            "iris: skipping %s",
                            event.get("eventId", "<no id>"),
                            exc_info=True,
                        )
                        skipped += 1
                        continue
                    by_id[record.source_observation_id] = record

                time.sleep(WINDOW_PAUSE)

            if skipped:
                log.warning("iris: skipped %d events", skipped)

        return list(by_id.values())


if __name__ == "__main__":
    records = IrisScraper().harvest(datetime.now(UTC) - timedelta(days=1))
    print(f"{len(records)} records")
