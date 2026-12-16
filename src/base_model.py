from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Any


@dataclass(frozen=True)
class PointingCoords:
    x_arcsec: float
    y_arcsec: float


@dataclass(frozen=True)
class FOV:
    width_arcsec: float
    height_arcsec: float

    def __post_init__(self):
        # FOV checks
        if not (self.height_arcsec > 0):
            raise ValueError(f"FOV height {self.height_arcsec} must be positive")
        if not (self.width_arcsec > 0):
            raise ValueError(f"FOV width {self.width_arcsec} must be positive")


class ObservationType(Enum):
    FULL_DISK = "disk"
    SUN_AS_STAR = "saas"
    POINTED = "pointed"


@dataclass(frozen=True)
class Record:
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

    def _raise_validation_error(self, message: str) -> None:
        raise ValueError(f"{self.source}/{self.source_observation_id}: {message}")

    def __post_init__(self) -> None:  #  data validation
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
    name: str

    @abstractmethod
    def harvest(self, since: datetime) -> list[Record]: ...
