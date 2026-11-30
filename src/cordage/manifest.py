from collections.abc import Mapping
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from cordage.exceptions import CordageError, DecodingError
from cordage.settings import Settings
from cordage.type_defs import Status
from cordage.utils.serialization import (
    from_dict,
    to_dict,
)

MANIFEST_VERSION = 1


@dataclass
class Manifest:
    function: str

    settings: Settings

    configuration: dict[str, Any]

    manifest_version: int = MANIFEST_VERSION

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
        version = data.get("manifest_version")
        if version is None:
            msg = (
                "Manifest has no `manifest_version` field. It was likely "
                "written by an older cordage and is not supported by this version."
            )
            raise DecodingError(msg)
        if type(version) is not int:
            msg = f"Manifest has an invalid `manifest_version`: {version!r} (expected an integer)."
            raise DecodingError(msg)
        if version != MANIFEST_VERSION:
            msg = (
                f"Unsupported `manifest_version` {version} "
                f"(this cordage supports {MANIFEST_VERSION})."
            )
            raise DecodingError(msg)
        return from_dict(cls, data)
