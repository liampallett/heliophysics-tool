from datetime import UTC, datetime

import httpx

from base_model import FOV, ObservationType, PointingCoords, Record

HCR_URL = "https://www.lmsal.com/hek/hcr"


class HCRError(Exception):
    """The HCR returned an error in its response body."""


def _fetch_window(client: httpx.Client, start: datetime, stop: datetime) -> list[dict]:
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
