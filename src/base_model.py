"""Core data model shared by every scraper and the storage layer.

A ``Record`` is one solar observation from any archive, normalised to a
common shape. Validation runs on construction, so an invalid record can
never exist: scrapers find out immediately when they map something wrong.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Any


@dataclass(frozen=True)
class PointingCoords:
    """Centre of a pointed observation in helioprojective coordinates.

    Attributes:
        x_arcsec: Solar-west offset from disk centre, in arcseconds.
        y_arcsec: Solar-north offset from disk centre, in arcseconds.
    """

    x_arcsec: float
    y_arcsec: float


@dataclass(frozen=True)
class FOV:
    """Field of view of an observation, in arcseconds.

    Attributes:
        width_arcsec: Width of the observed region. Must be positive.
        height_arcsec: Height of the observed region. Must be positive.

    Raises:
        ValueError: If either dimension is zero, negative or NaN.
    """

    width_arcsec: float
    height_arcsec: float

    def __post_init__(self):
        """Reject non-positive or NaN dimensions."""
        # FOV checks
        if not (self.height_arcsec > 0):
            raise ValueError(f"FOV height {self.height_arcsec} must be positive")
        if not (self.width_arcsec > 0):
            raise ValueError(f"FOV width {self.width_arcsec} must be positive")


class ObservationType(Enum):
    """What part of the Sun an observation covers.

    The value is the string stored in the database.
    """

    FULL_DISK = "disk"
    SUN_AS_STAR = "saas"
    POINTED = "pointed"


@dataclass(frozen=True)
class Record:
    """One solar observation, normalised from any source archive.

    Attributes:
        source: Name of the archive the record came from, e.g. ``"iris"``.
        source_observation_id: The archive's own unique, stable ID for the
            observation. Together with ``source``, the primary key.
        instrument: Instrument or telescope name, e.g. ``"IRIS"``.
        start_time: Start of the observation. Must be timezone-aware UTC.
        end_time: End of the observation. Must be timezone-aware UTC and
            not before ``start_time``.
        observation_type: Whether the observation is pointed, full disk or
            Sun-as-a-star.
        observable: Spectral lines, wavelengths or bands observed.
        data_link: URL of the full data in its home archive.
        raw_header: The complete original header or record, stored as-is.
        pointing_coords: Centre of the field of view. Required for pointed
            observations and forbidden for all others.
        fov: Size of the observed region, where the source provides it.
        is_calibration: Whether the observation was taken for instrument
            calibration rather than science. Defaults to ``False``.

    Raises:
        ValueError: If any validation rule fails. The message is prefixed
            with ``source/source_observation_id`` to identify the record.
    """

    source: str
    source_observation_id: str
    instrument: str
    start_time: datetime
    end_time: datetime
    observation_type: ObservationType
    observable: list[str]
    data_link: str
    raw_header: dict[str, Any]

    pointing_coords: PointingCoords | None = None
    fov: FOV | None = None
    is_calibration: bool = False

    def _raise_validation_error(self, message: str) -> None:
        """Raise a ValueError prefixed with this record's source and ID.

        Args:
            message: Description of the rule that failed.

        Raises:
            ValueError: Always.
        """
        raise ValueError(f"{self.source}/{self.source_observation_id}: {message}")

    def __post_init__(self) -> None:  #  data validation
        """Validate times, ordering and pointing against the observation type."""
        # naive timezone checks
        if self.start_time.tzinfo is None:
            self._raise_validation_error(f"start time {self.start_time} is naive")
        if self.end_time.tzinfo is None:
            self._raise_validation_error(f"end time {self.end_time} is naive")

        # UTC checks
        if self.start_time.utcoffset() != timedelta(0):
            self._raise_validation_error(f"start time {self.start_time} is not in UTC")
        if self.end_time.utcoffset() != timedelta(0):
            self._raise_validation_error(f"end time {self.end_time} is not in UTC")

        # check end is not before start
        if self.end_time < self.start_time:
            self._raise_validation_error(
                f"end time {self.end_time} happens before start time {self.start_time}"
            )

        # POINTED requires coords
        if (
            self.observation_type == ObservationType.POINTED
            and self.pointing_coords is None
        ):
            self._raise_validation_error("pointed observation requires coords")

        # FULL_DISK and SUN_AS_STAR don't have coords
        if (
            self.observation_type == ObservationType.FULL_DISK
            and self.pointing_coords is not None
        ):
            self._raise_validation_error("full disk observation should not have coords")
        if (
            self.observation_type == ObservationType.SUN_AS_STAR
            and self.pointing_coords is not None
        ):
            self._raise_validation_error(
                "sun-as-a-star observation should not have coords"
            )


class Scraper(ABC):
    """Contract every source archive's scraper implements.

    Attributes:
        name: Short identifier for the source, used as ``Record.source``.
    """

    name: str

    @abstractmethod
    def harvest(self, since: datetime) -> list[Record]:
        """Fetch every observation from ``since`` until now.

        Args:
            since: Earliest time to harvest from, as a UTC datetime.

        Returns:
            Validated records, with no duplicate IDs.
        """
        ...
