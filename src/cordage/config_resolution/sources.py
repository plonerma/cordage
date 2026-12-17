"""Build run inputs from configuration sources.

``load_config`` is the only filesystem step; the builders work on plain
dictionaries.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cordage.exceptions import ConfigConflictError
from cordage.series_spec import SeriesSpec
from cordage.settings import Settings
from cordage.type_defs import TrialIndices
from cordage.utils.config_updates import apply_updates
from cordage.utils.dict_io import read_dict_from_file
from cordage.utils.field_path import ConfigFieldPath
from cordage.utils.provenance import Origin, ProvenanceNode
from cordage.utils.type_resolution import config_output_dir_type

if TYPE_CHECKING:
    from _typeshed import DataclassInstance


@dataclass
class MergedConfig:
    """Merged config values, reserved fields, and their provenance."""

    base_config: dict[str, Any]
    series_spec: SeriesSpec
    trial_indices: TrialIndices | None
    output_dir: Path | None
    comment: str
    origins: ProvenanceNode = field(default_factory=ProvenanceNode.mapping)


@dataclass
class ConfigSource:
    """One normalized source of configuration values."""

    updates: list[tuple[ConfigFieldPath, Any]]
    origin: Origin
    comment: str | None = None
    output_dir: str | PathLike | None = None
    series_spec: SeriesSpec | None = None
    trial_indices: TrialIndices | None = None

    @classmethod
    def from_data(
        cls,
        data: Mapping[str, Any] | None,
        origin: Origin,
        *,
        settings: Settings,
    ) -> "ConfigSource":
        """Parse user keys and extract reserved fields."""
        reserved = settings.reserved_keys()
        updates: list[tuple[ConfigFieldPath, Any]] = []
        comment: str | None = None
        output_dir: str | PathLike | None = None
        series_spec: SeriesSpec | None = None
        trial_indices: TrialIndices | None = None

        for key, value in (data or {}).items():
            path = ConfigFieldPath.parse(key) if isinstance(key, str) else ConfigFieldPath(key)
            name = path[0] if path else key
            if settings.config_only or name not in reserved:
                updates.append((path, value))
                continue
            nested = _value_at(path[1:], value)
            if name == settings._experiment_comment_key:
                comment = nested
            elif name == settings.param_name_output_dir:
                output_dir = nested
            elif name == settings._series_spec_key:
                series_spec = nested
            elif name == settings._trial_indices_key:
                trial_indices = nested
        return cls(
            updates=updates,
            origin=origin,
            comment=comment,
            output_dir=output_dir,
            series_spec=series_spec,
            trial_indices=trial_indices,
        )


def _value_at(tokens: tuple[str | int, ...], value: Any) -> Any:
    """Build the value of a reserved field from trailing path tokens."""
    if not tokens:
        return value
    nested: dict[Any, Any] = {}
    current = nested
    for token in tokens[:-1]:
        child: dict[Any, Any] = {}
        current[token] = child
        current = child
    current[tokens[-1]] = value
    return nested


def load_config(path: PathLike) -> dict[str, Any]:
    """Read a configuration file into a dictionary."""
    return read_dict_from_file(path)


def validate_config_files(
    files: Sequence[tuple[PathLike, Mapping[str, Any]]],
    *,
    settings: Settings,
) -> None:
    """Reject reserved keys supplied by more than one config file."""
    reserved_keys = settings.reserved_keys()
    seen: dict[str, PathLike] = {}
    for path, data in files:
        for key in data:
            name = ConfigFieldPath.parse(key)[0] if isinstance(key, str) else key
            if name not in reserved_keys:
                continue
            if name in seen:
                if seen[name] == path:
                    msg = (
                        f"Reserved key '{name}' may appear only once in a config file; "
                        f"found twice in {path}."
                    )
                else:
                    msg = (
                        f"Reserved key '{name}' may appear in only one config file; "
                        f"found in {seen[name]} and {path}."
                    )
                raise ConfigConflictError(msg)
            seen[name] = path


def load_config_sources(paths: Sequence[PathLike], *, settings: Settings) -> list[ConfigSource]:
    """Read config files as ordered sources."""
    files = [(path, load_config(path)) for path in paths]
    validate_config_files(files, settings=settings)
    return [
        ConfigSource.from_data(data, Origin(kind="file", source=Path(path)), settings=settings)
        for path, data in files
    ]


def merge_config_sources(sources: Sequence[ConfigSource], *, settings: Settings) -> MergedConfig:
    """Join ordered sources into the inputs for one run."""
    ignored_keys = (
        settings.reserved_keys() if settings.config_only else settings.provenance_ignored_keys()
    )
    origins = ProvenanceNode.mapping()
    base_config: dict[str, Any] = {}
    comments: list[str] = []
    output_dir: Path | None = None
    series_spec: SeriesSpec = None
    trial_indices: TrialIndices | None = None

    for source in sources:
        # Reserved keys stay in the config (config-only) or were
        # already extracted (normal); only provenance is filtered.
        updates = source.updates
        apply_updates(base_config, updates)
        origins.record_source_batch(updates, source.origin, ignore=ignored_keys)
        if settings.config_only:
            continue
        if source.comment:
            comments.append(source.comment)
        if source.output_dir is not None:
            output_dir = Path(source.output_dir)
            origins.record_source(
                (settings.param_name_output_dir,), source.output_dir, source.origin
            )
        if source.series_spec is not None:
            series_spec = source.series_spec
        if source.trial_indices is not None:
            trial_indices = source.trial_indices

    return MergedConfig(
        base_config=base_config,
        series_spec=series_spec,
        trial_indices=trial_indices,
        output_dir=output_dir,
        comment=join_comments(comments),
        origins=origins,
    )


def record_generated_output_dir(
    origins: ProvenanceNode,
    config_cls: type["DataclassInstance"] | None,
    settings: Settings,
) -> None:
    """Record a generated output dir when no source supplied one."""
    key = settings.param_name_output_dir
    if settings.config_only or config_cls is None or origins.node_at((key,)) is not None:
        return
    if config_output_dir_type(config_cls, key) is not None:
        origins.record_source((key,), None, Origin(kind="generated"))


def join_comments(comments: Iterable[str | None]) -> str:
    """Join non-empty comments in source order."""
    return "\n\n".join(comment for comment in comments if comment)
