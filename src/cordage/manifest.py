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
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace
from datetime import datetime, timedelta
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from cordage.annotations import AnnotationsMixin, load_annotations, save_annotations
from cordage.exceptions import CordageError, DecodingError
from cordage.settings import Settings
from cordage.type_defs import ConfigFieldPath, Status
from cordage.utils.atomic_io import atomic_write
from cordage.utils.dict_io import read_dict_from_file
from cordage.utils.nested import nest_items
from cordage.utils.provenance import Origin, ProvenanceEntry, ProvenanceMap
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

logger = logging.getLogger("cordage")


def manifest_path(output_dir: PathLike) -> Path:
    return Path(output_dir) / "cordage.json"


def save_manifest(manifest: "Manifest") -> None:
    def invalid_obj_default(obj: object) -> None:
        logger.warning("Cannot serialize %s", str(obj))

    if manifest.output_dir is None:
        msg = "Cannot save a manifest whose output_dir is not set."
        raise CordageError(msg)

    path = manifest_path(manifest.output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)

    data = manifest.to_dict()
    result = sanitize_for_json(data.get("result"), "result")
    if result is DROPPED:
        # the result itself is not serializable at all: drop the key
        data.pop("result", None)
    else:
        data["result"] = result

    with atomic_write(path) as fp:
        json.dump(data, fp, indent=4, default=invalid_obj_default)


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


def _origin_to_dict(origin: Origin) -> dict[str, Any]:
    """Serialize one origin, converting paths inside lists."""
    return {
        "kind": origin.kind,
        "source": str(origin.source) if origin.source is not None else None,
        "sha256": origin.sha256,
    }


def _origin_from_dict(data: Mapping[str, Any]) -> Origin:
    """Rebuild an origin from its serialized form."""
    source = data.get("source")
    return Origin(
        kind=data["kind"],
        source=Path(source) if source is not None else None,
        sha256=data.get("sha256"),
    )


def _merge_defaults(target: dict[str, Any], defaults: Mapping[str, Any]) -> None:
    """Fill missing config values from defaults; supplied values win."""
    for key, value in defaults.items():
        if key not in target:
            target[key] = deepcopy(value)
        elif isinstance(value, Mapping) and isinstance(target[key], dict):
            _merge_defaults(target[key], value)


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

    provenance: ProvenanceMap = field(default_factory=ProvenanceMap)

    # values filled from defaults; storage is decided by the writer
    defaults: dict[ConfigFieldPath, Any] = field(default_factory=dict, repr=False)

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

    @property
    def manifest_path(self) -> Path:
        if self.output_dir is None:
            msg = "The manifest has not been assigned an output directory yet."
            raise CordageError(msg)
        return manifest_path(self.output_dir)

    def replace(self, **changes) -> "Manifest":
        return dataclass_replace(self, **changes)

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
        return [
            path
            for path, entry in self.provenance.items()
            if entry.winner.kind == "default-unknown"
        ]

    def config(self, *, include_defaults: bool = True) -> dict[str, Any]:
        """Return a view of the config values used by the run."""
        data = deepcopy(self.configuration)
        if include_defaults:
            _merge_defaults(data, nest_items(self.defaults.items()))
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
        data = to_dict(self)
        # annotations live in annotations.json, not in cordage.json
        data.pop("annotations", None)
        # series members are loaded on demand, not persisted
        data.pop("member_manifests", None)
        # dotted keys are JSON-safe; sorted for stable order
        defaults = {
            str(path): value
            for path, value in sorted(self.defaults.items(), key=lambda item: str(item[0]))
        }
        data["defaults"] = to_dict(defaults)
        data["provenance"] = {
            str(path): {"origins": [_origin_to_dict(origin) for origin in entry.origins]}
            for path, entry in sorted(self.provenance.items(), key=lambda item: str(item[0]))
        }
        return data

    @classmethod
    def from_dict(cls, data: Mapping) -> "Manifest":
        data = dict(data)
        # ignore annotations smuggled into the manifest file
        data.pop("annotations", None)
        data.pop("member_manifests", None)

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

        defaults_data = data.pop("defaults", {})
        provenance_data = data.pop("provenance", {})
        manifest = from_dict(cls, data)
        manifest.defaults = {
            ConfigFieldPath(tuple(path.split("."))): value for path, value in defaults_data.items()
        }
        manifest.provenance = ProvenanceMap(
            (
                ConfigFieldPath(tuple(path.split("."))),
                ProvenanceEntry(tuple(_origin_from_dict(origin) for origin in entry["origins"])),
            )
            for path, entry in provenance_data.items()
        )
        return manifest

    # --- persistence --------------------------------------------------

    def save_manifest(self) -> None:
        save_manifest(self)

    def save(self) -> None:
        """Persist both halves of the record (manifest first)."""
        save_manifest(self)
        save_annotations(self.annotations_path, self.annotations)
