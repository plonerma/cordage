"""The run record.

A single :class:`Manifest` captures everything Cordage persists about
one run: the contents of ``cordage.json`` (written by Cordage) plus the
user-editable ``annotations.json`` (tags and comment) sitting next to
it. The two files have different writers and tolerances: the manifest is
machine-written and its loading is strict about versioning, annotations
load tolerantly.
"""

import json
import logging
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field, fields
from dataclasses import replace as dataclass_replace
from datetime import datetime, timedelta
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from cordage.annotations import AnnotationsMixin, load_annotations, save_annotations
from cordage.exceptions import CordageError, DecodingError
from cordage.settings import Settings
from cordage.type_defs import Status
from cordage.utils.atomic_io import atomic_write
from cordage.utils.config_updates import apply_default_updates
from cordage.utils.dict_io import read_dict_from_file
from cordage.utils.field_path import ConfigFieldPath
from cordage.utils.provenance import ProvenanceNode
from cordage.utils.serialization import (
    DROPPED,
    from_dict,
    sanitize_for_json,
    to_dict,
)
from cordage.utils.type_resolution import config_output_dir_type

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

ConfigT = TypeVar("ConfigT", bound="DataclassInstance")

MANIFEST_VERSION = 2

NON_PERSISTED_FIELDS = frozenset({"annotations", "member_manifests"})

logger = logging.getLogger("cordage")


def manifest_path(output_dir: PathLike) -> Path:
    return Path(output_dir) / "cordage.json"


def save_manifest(manifest: "Manifest") -> None:
    if manifest.output_dir is None:
        msg = "Cannot save a manifest whose output_dir is not set."
        raise CordageError(msg)

    path = manifest_path(manifest.output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)

    data = manifest.to_dict()
    for key, value in list(data.items()):
        cleaned = sanitize_for_json(value, key)
        if cleaned is DROPPED:
            data.pop(key)
        else:
            data[key] = cleaned

    with atomic_write(path) as fp:
        json.dump(data, fp, indent=4)


def load_manifest(path: str | PathLike) -> "Manifest":
    path = Path(path)
    if path.suffix != ".json":
        path = path / "cordage.json"

    manifest = Manifest.from_dict(read_dict_from_file(path))

    if manifest.output_dir != path.parent:
        logger.info(
            "Output dir is not correct anymore. Changing it to the actual directory "
            f"({manifest.output_dir} -> {path.parent})"
        )
        manifest.output_dir = path.parent

    manifest.annotations = load_annotations(path.parent / "annotations.json")

    return manifest


@dataclass
class Manifest(AnnotationsMixin):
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

    provenance: ProvenanceNode = field(default_factory=ProvenanceNode.mapping)

    # user-editable; persisted to annotations.json
    annotations: dict[str, Any] = field(default_factory=dict, repr=False)

    # loaded member records of a series; never persisted
    member_manifests: list["Manifest"] = field(default_factory=list, repr=False)

    @property
    def duration(self) -> timedelta:
        if self.end_time is None or self.start_time is None:
            msg = "duration is only available after the experiment has finished."
            raise CordageError(msg)

        return self.end_time - self.start_time

    def replace_for_trial(
        self,
        *,
        configuration: dict[str, Any] | None = None,
        additional_info: dict[str, Any] | None = None,
        provenance: ProvenanceNode | None = None,
    ) -> "Manifest":
        """Return a new Manifest for one trial of this series.

        Every field is inherited except the trial-specific ones:
        `output_dir`, `parent_dir`, `configuration`, `additional_info`,
        `annotations` and `status` are reset. Provenance defaults to a
        copy of this record's tree. Mutable values are passed through
        as supplied, so callers wanting isolation provide the copies.
        """
        if additional_info is not None and not isinstance(additional_info, dict):
            msg = f"additional_info must be a dict, got {type(additional_info).__name__}"
            raise TypeError(msg)

        return dataclass_replace(
            self,
            output_dir=None,
            configuration={} if configuration is None else configuration,
            additional_info={} if additional_info is None else additional_info,
            annotations={},
            status=Status.UNKNOWN,
            parent_dir=None,
            provenance=self.provenance.copy() if provenance is None else provenance,
        )

    @property
    def is_series(self) -> bool:
        return isinstance(self.configuration, dict) and "series_spec" in self.configuration

    def has_status(self, *status: Status) -> bool:
        """Whether the record has one of the given statuses."""
        return len(status) == 0 or self.status in status

    @property
    def resolved_complete(self) -> bool:
        """Whether the record holds every value used by the run."""
        return not self.skipped_fields()

    def skipped_fields(self) -> list[ConfigFieldPath]:
        """Paths whose defaults could not be recorded for a rerun."""
        return self.provenance.unrecorded_defaults()

    def config(self, *, include_defaults: bool = True) -> dict[str, Any]:
        """Return a view of the config values used by the run."""
        data = deepcopy(self.configuration)
        if include_defaults:
            apply_default_updates(data, self.provenance.recorded_defaults())
            for path in self.skipped_fields():
                logger.warning(
                    "Field '%s' is left to its default factory; "
                    "its default may change in the future.",
                    path,
                )
        return data

    def derive_config(self, *, include_defaults: bool = True) -> dict[str, Any]:
        """Build a config dict for a rerun of this experiment.

        Defaults are included unless asked for the passed view, so a
        rerun keeps the original values even if class defaults change.
        """
        return self.config(include_defaults=include_defaults)

    def typed_config(self, config_cls: type[ConfigT]) -> ConfigT:
        """Build typed config, injecting output dir if expected."""
        data = self.config(include_defaults=False)
        key = self.settings.param_name_output_dir
        output_dir_type = config_output_dir_type(config_cls, key)
        if output_dir_type is not None and self.output_dir is not None:
            data[key] = output_dir_type(self.output_dir)
        return from_dict(config_cls, data, strict=self.settings.strict_mode)

    def members(self, *, reload: bool = False) -> list["Manifest"]:
        """Load a series' members from its output directory."""
        if not self.is_series or self.output_dir is None:
            return []
        if self.member_manifests and not reload:
            return self.member_manifests

        members = []
        for child in sorted(self.output_dir.iterdir()):
            if not child.is_dir() or not (child / "cordage.json").exists():
                continue
            member = load_manifest(child)
            member.load_annotations()
            members.append(member)
        self.member_manifests = members
        return members

    def to_dict(self) -> dict:
        # Non-persisted fields are skipped. A field-wise build avoids
        # deep-copying the result on every save.
        data = {
            f.name: to_dict(getattr(self, f.name))
            for f in fields(self)
            if f.name not in NON_PERSISTED_FIELDS and f.name != "provenance"
        }
        data["provenance"] = self.provenance.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: Mapping) -> "Manifest":
        data = dict(data)
        # ignore non-persisted fields smuggled into the manifest file
        for name in NON_PERSISTED_FIELDS:
            data.pop(name, None)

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

        provenance_data = data.pop("provenance", None)
        manifest = from_dict(cls, data)
        if provenance_data is not None:
            manifest.provenance = ProvenanceNode.from_dict(provenance_data)
        return manifest

    def save(self) -> None:
        """Persist both halves of the record (manifest first)."""
        save_manifest(self)
        save_annotations(self.annotations_path, self.annotations)
