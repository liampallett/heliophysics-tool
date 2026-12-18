from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from base_model import FOV, ObservationType, PointingCoords, Record, Scraper

START = datetime(2026, 11, 21, 18, 19, tzinfo=UTC)
END = datetime(2026, 11, 21, 19, 25, tzinfo=UTC)
BST = timezone(timedelta(hours=1))


@pytest.fixture
def pointed_record() -> Record:
    return Record(
        source="iris",
        source_observation_id="3620258102",
        instrument="IRIS",
        start_time=START,
        end_time=END,
        observation_type=ObservationType.POINTED,
        observable="Mg II k",
        data_link="https://example.com/iris/3620258102",
        raw_header={"OBSID": 3620258102},
        pointing_coords=PointingCoords(x_arcsec=925.0, y_arcsec=201.0),
        fov=FOV(width_arcsec=60.0, height_arcsec=65.0),
    )


@pytest.fixture
def full_disk_record() -> Record:
    return Record(
        source="chrotel",
        source_observation_id="chrotel-20261121-0800",
        instrument="CHROTEL",
        start_time=START,
        end_time=END,
        observation_type=ObservationType.FULL_DISK,
        observable="H-alpha",
        data_link="https://example.com/chrotel/20261121",
        raw_header={},
    )


# --- valid records -----------------------------------------------------------


def test_valid_pointed_record_builds(pointed_record):
    assert pointed_record.observation_type is ObservationType.POINTED


def test_valid_full_disk_record_builds(full_disk_record):
    assert full_disk_record.pointing_coords is None


def test_valid_sun_as_star_record_builds(full_disk_record):
    record = replace(full_disk_record, observation_type=ObservationType.SUN_AS_STAR)
    assert record.observation_type is ObservationType.SUN_AS_STAR


def test_end_equal_to_start_is_allowed(pointed_record):
    record = replace(pointed_record, end_time=pointed_record.start_time)
    assert record.end_time == record.start_time


def test_record_is_frozen(pointed_record):
    with pytest.raises(AttributeError):
        pointed_record.instrument = "SST"


# --- times -------------------------------------------------------------------


@pytest.mark.parametrize("field", ["start_time", "end_time"])
def test_rejects_naive_datetime(pointed_record, field):
    naive = getattr(pointed_record, field).replace(tzinfo=None)
    with pytest.raises(ValueError, match="naive"):
        replace(pointed_record, **{field: naive})


@pytest.mark.parametrize("field", ["start_time", "end_time"])
def test_rejects_non_utc_datetime(pointed_record, field):
    shifted = getattr(pointed_record, field).astimezone(BST)
    with pytest.raises(ValueError, match="not in UTC"):
        replace(pointed_record, **{field: shifted})


def test_rejects_end_before_start(pointed_record):
    with pytest.raises(ValueError, match="before start"):
        replace(pointed_record, end_time=START - timedelta(seconds=1))


# --- observation type and pointing -------------------------------------------


def test_pointed_requires_coords(pointed_record):
    with pytest.raises(ValueError, match="requires coords"):
        replace(pointed_record, pointing_coords=None)


@pytest.mark.parametrize(
    "obs_type", [ObservationType.FULL_DISK, ObservationType.SUN_AS_STAR]
)
def test_non_pointed_rejects_coords(full_disk_record, obs_type):
    with pytest.raises(ValueError, match="should not have coords"):
        replace(
            full_disk_record,
            observation_type=obs_type,
            pointing_coords=PointingCoords(0.0, 0.0),
        )


def test_error_message_names_the_record(pointed_record):
    with pytest.raises(ValueError, match=r"^iris/3620258102: "):
        replace(pointed_record, pointing_coords=None)


# --- field of view -----------------------------------------------------------


@pytest.mark.parametrize(
    "width, height",
    [
        (0.0, 5.0),
        (5.0, 0.0),
        (-1.0, 5.0),
        (5.0, -1.0),
        (float("nan"), 5.0),
        (5.0, float("nan")),
    ],
)
def test_fov_rejects_invalid_size(width, height):
    with pytest.raises(ValueError):
        FOV(width_arcsec=width, height_arcsec=height)


def test_fov_accepts_positive_size():
    fov = FOV(width_arcsec=0.5, height_arcsec=120.0)
    assert fov.width_arcsec == 0.5


# --- scraper contract --------------------------------------------------------


def test_scraper_without_harvest_cannot_be_instantiated():
    class BrokenScraper(Scraper):
        name = "broken"

    with pytest.raises(TypeError):
        BrokenScraper()


def test_scraper_with_harvest_can_be_instantiated():
    class StubScraper(Scraper):
        name = "stub"

        def harvest(self, since):
            return []

    assert StubScraper().harvest(START) == []


def test_is_calibration_defaults_to_false(pointed_record):
    assert pointed_record.is_calibration is False
