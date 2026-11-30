from collections.abc import Mapping
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from cordage.exceptions import CordageError
from cordage.settings import Settings
from cordage.type_defs import Status
from cordage.utils.serialization import (
    from_dict,
    to_dict,
)


@dataclass
class Manifest:
    function: str

    settings: Settings

    configuration: dict[str, Any]

    output_dir: Path | None = None
    status: Status = Status.UNKNOWN

    start_time: datetime | None = None
    end_time: datetime | None = None

    result: Any = None

    parent_dir: Path | None = None

    additional_info: dict = field(default_factory=dict)

    @property
    def duration(self) -> timedelta:
        if self.end_time is None or self.start_time is None:
            msg = "duration is only available after the experiment has finished."
            raise CordageError(msg)

        return self.end_time - self.start_time

    def replace(self, **changes) -> "Manifest":
        return dataclass_replace(self, **changes)

    @property
    def is_series(self) -> bool:
        return isinstance(self.configuration, dict) and "series_spec" in self.configuration

    def to_dict(self) -> dict:
        return to_dict(self)

    @classmethod
    def from_dict(cls, data: Mapping) -> "Manifest":
        return from_dict(cls, data)
