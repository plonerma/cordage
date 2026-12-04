"""Merge configuration-file data with parsed CLI arguments.

``load_config`` is the only filesystem step; ``merge_config`` is pure
and works on plain dictionaries.
"""

import dataclasses
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from os import PathLike
from pathlib import Path
from types import UnionType
from typing import TYPE_CHECKING, Annotated, Any, Union, cast, get_args, get_origin

from cordage.exceptions import ConfigConflictError
from cordage.series_spec import SeriesSpec
from cordage.settings import Settings
from cordage.type_defs import ConfigFieldPath, ConfigFieldPathLike, TrialIndices
from cordage.utils.dict_io import read_dict_from_file
from cordage.utils.nested import nest_items
from cordage.utils.provenance import Origin, ProvenanceMap
from cordage.utils.type_resolution import config_output_dir_type, resolve_type_annotations

if TYPE_CHECKING:
    from _typeshed import DataclassInstance


@dataclass
class RunInputs:
    """The merged inputs used to construct a run."""

    base_config: dict[str, Any]
    series_spec: SeriesSpec
    trial_indices: TrialIndices | None
    output_dir: Path | None
    cli_comment: str | None
    file_comment: str | None
    origins: ProvenanceMap = field(default_factory=ProvenanceMap)


def load_config(path: PathLike) -> dict[str, Any]:
    """Read a configuration file into a dictionary."""
    return read_dict_from_file(path)


def validate_config_files(
    files: Sequence[tuple[PathLike, Mapping[str, Any]]],
    *,
    settings: Settings,
) -> None:
    """Reject reserved keys supplied by more than one config file.

    Validation runs on raw file data, before normalization or merging,
    so dotted spellings such as ``__series__.alpha`` count too and the
    message can name both files.
    """
    reserved_keys = settings.reserved_keys()
    seen: dict[str, PathLike] = {}
    for path, data in files:
        for key in data:
            name = key.split(".", 1)[0] if isinstance(key, str) else key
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


def load_configs(
    paths: Sequence[PathLike], *, settings: Settings
) -> tuple[dict[str, Any], ProvenanceMap]:
    """Load config files and merge them left to right.

    Nested dictionaries are deep-merged; lists and other values from a
    later file replace earlier ones. Also returns the origin recorded
    for each config field the files supply.
    """
    files: list[tuple[PathLike, dict[str, Any]]] = [(path, load_config(path)) for path in paths]
    validate_config_files(files, settings=settings)

    ignored_keys = settings.provenance_ignored_keys()
    origins = ProvenanceMap()
    merged: dict[str, Any] = {}
    for path, data in files:
        origins.merge_source(
            config=merged,
            update=nest_items(data.items()),
            origin=Origin(kind="file", source=Path(path)),
            ignore=ignored_keys,
        )
    return merged, origins


def merge_config(
    cli_data: dict[str, Any],
    file_data: dict[str, Any] | None,
    file_origins: ProvenanceMap | None = None,
    *,
    settings: Settings,
) -> RunInputs:
    """Overlay parsed CLI arguments on configuration-file data.

    CLI values win over file values; nested dictionaries are
    deep-merged. Cordage's reserved keys are extracted into the
    returned ``RunInputs`` rather than remaining in ``base_config``.
    Neither input is modified.
    """
    cli_data = dict(cli_data)
    ignored_keys = settings.provenance_ignored_keys()
    origins = ProvenanceMap(file_origins or {})
    output_dir_key = settings.param_name_output_dir

    cli_comment: str | None = None
    cli_output_dir: Path | None = None
    if not settings.config_only:
        cli_comment = cli_data.pop(settings._experiment_comment_key, None)
        cli_output_dir = cli_data.pop(output_dir_key, None)

    cli_data = nest_items(cli_data.items())

    series_spec: SeriesSpec = None
    file_comment: str | None = None
    file_output_dir: Path | None = None
    if file_data is not None:
        file_data = nest_items(deepcopy(file_data).items())
        series_spec = file_data.pop(settings._series_spec_key, None)
        if not settings.config_only:
            file_output_dir = file_data.pop(output_dir_key, None)
        base_config = file_data
        if not settings.config_only:
            file_comment = base_config.pop(settings._experiment_comment_key, None)
    else:
        base_config = cli_data

    origins.merge_source(
        config=base_config,
        update=cli_data,
        origin=Origin(kind="cli"),
        ignore=ignored_keys,
    )

    trial_indices = base_config.pop(settings._trial_indices_key, None)
    chosen_output_dir = cli_output_dir if cli_output_dir is not None else file_output_dir
    output_dir = Path(chosen_output_dir) if chosen_output_dir is not None else None

    if cli_output_dir is not None:
        origins.add((output_dir_key,), Origin(kind="cli"))

    origins.check_overlaps(error=settings.overlap_error)

    return RunInputs(
        base_config=base_config,
        series_spec=series_spec,
        trial_indices=trial_indices,
        output_dir=output_dir,
        cli_comment=cli_comment,
        file_comment=file_comment,
        origins=origins,
    )


def record_generated_output_dir(
    origins: ProvenanceMap,
    config_cls: type["DataclassInstance"] | None,
    settings: Settings,
) -> None:
    """Record a generated output dir when no source supplied one."""
    key = settings.param_name_output_dir
    if settings.config_only or config_cls is None or key in origins:
        return
    if config_output_dir_type(config_cls, key) is not None:
        origins.add((key,), Origin(kind="generated"))


def combine_comments(file_comment: str | None, cli_comment: str | None) -> str:
    """Combine a comment from the config file with one from the CLI."""
    if cli_comment is not None and file_comment is not None:
        return file_comment + "\n\n" + cli_comment
    return file_comment or cli_comment or ""


def _accepted_types(annotation: Any) -> tuple[Any, ...]:
    """Flatten Annotated/InitVar and Union/Optional into branches."""
    origin = get_origin(annotation)
    if origin in (Annotated, dataclasses.InitVar):
        return _accepted_types(get_args(annotation)[0])
    if origin in (Union, UnionType):
        return tuple(branch for arg in get_args(annotation) for branch in _accepted_types(arg))
    return (annotation,)


def _unwrap_annotation(annotation: Any) -> Any:
    """Pick a branch to inspect, preferring a dataclass in a union."""
    branches = [arg for arg in _accepted_types(annotation) if arg is not type(None)]
    if not branches:
        return type(None)
    return next((arg for arg in branches if dataclasses.is_dataclass(arg)), branches[0])


def _record_nested_defaults_for_given_value(
    annotation: Any,
    given_value: Any,
    *,
    prefix: ConfigFieldPathLike,
    origins: ProvenanceMap,
    defaults: dict[ConfigFieldPath, Any],
) -> None:
    """Record defaults for fields missing from a given nested value.

    Given leaves are not defaults; dacite handles them, so no entry is
    recorded for them here.
    """
    annotation = _unwrap_annotation(annotation)

    # Given partial mappings need their missing defaults found.
    if dataclasses.is_dataclass(annotation):
        if isinstance(given_value, Mapping):
            _resolve_dataclass_fields(
                annotation,
                given_value,
                prefix=prefix,
                origins=origins,
                defaults=defaults,
            )
        return

    # Containers are walked only to reach nested dataclasses.
    args = get_args(annotation)
    origin = get_origin(annotation)

    if origin in (list, set, frozenset, tuple) and isinstance(
        given_value, (list, tuple, set, frozenset)
    ):
        item_type = next((arg for arg in args if dataclasses.is_dataclass(arg)), Any)
        for item in given_value:
            _record_nested_defaults_for_given_value(
                item_type, item, prefix=prefix, origins=origins, defaults=defaults
            )
        return

    if origin is dict and isinstance(given_value, Mapping):
        value_type = args[1] if len(args) > 1 else Any
        for item in given_value.values():
            _record_nested_defaults_for_given_value(
                value_type, item, prefix=prefix, origins=origins, defaults=defaults
            )


def _record_field_default(
    spec: dataclasses.Field[Any],
    hint: Any,
    path: ConfigFieldPath,
    *,
    origins: ProvenanceMap,
    defaults: dict[ConfigFieldPath, Any],
) -> None:
    """Record how one absent field receives its default."""
    default = spec.default
    factory = spec.default_factory
    if default is not dataclasses.MISSING:
        if any(dataclasses.is_dataclass(t) for t in _accepted_types(hint)) and (
            isinstance(default, Mapping) or dataclasses.is_dataclass(default)
        ):
            # dacite applies field defaults; not replayable.
            origins.add_default_origin(path, unknown=True)
        elif origins.add_default_origin(path):
            defaults[path] = default
        return

    if dataclasses.is_dataclass(factory) and factory in _accepted_types(hint):
        # Dataclass factory: walk the spec, do not instantiate.
        _resolve_dataclass_fields(
            cast("type[DataclassInstance]", factory),
            {},
            prefix=path,
            origins=origins,
            defaults=defaults,
        )
    elif factory in (list, dict, set, frozenset, tuple):
        # Empty builtin collections need no inspection.
        if origins.add_default_origin(path):
            defaults[path] = factory()
    elif factory is not dataclasses.MISSING:
        # Opaque or unaccepted factory: it fires at construction.
        origins.add_default_origin(path, unknown=True)
    # Required fields are left for dacite to reject.


def _record_initvar_default(
    cls: type["DataclassInstance"],
    name: str,
    path: ConfigFieldPath,
    *,
    origins: ProvenanceMap,
    defaults: dict[ConfigFieldPath, Any],
) -> None:
    """Record one absent InitVar's class-attribute default."""
    default = getattr(cls, name, dataclasses.MISSING)
    if default is not dataclasses.MISSING and origins.add_default_origin(path):
        defaults[path] = default


def _resolve_dataclass_fields(
    cls: type["DataclassInstance"],
    given_values: Mapping[str, Any],
    *,
    prefix: ConfigFieldPathLike,
    origins: ProvenanceMap,
    defaults: dict[ConfigFieldPath, Any],
) -> None:
    """Record a dataclass's defaults, without building a config."""
    hints = resolve_type_annotations(cls, include_extras=True)

    for spec in dataclasses.fields(cls):
        if not spec.init:
            continue
        hint = hints.get(spec.name, spec.type)
        path = ConfigFieldPath((*prefix, spec.name))
        if spec.name in given_values:
            # Given fields keep the origin recorded by their source.
            _record_nested_defaults_for_given_value(
                hint,
                given_values[spec.name],
                prefix=path,
                origins=origins,
                defaults=defaults,
            )
        else:
            _record_field_default(spec, hint, path, origins=origins, defaults=defaults)

    # InitVars are not fields; their defaults are class attributes.
    field_names = {spec.name for spec in dataclasses.fields(cls)}
    for name, hint in hints.items():
        if name in field_names:
            continue
        path = ConfigFieldPath((*prefix, name))
        if name in given_values:
            _record_nested_defaults_for_given_value(
                hint, given_values[name], prefix=path, origins=origins, defaults=defaults
            )
        else:
            _record_initvar_default(cls, name, path, origins=origins, defaults=defaults)


def resolve_defaults_with_provenance(
    config_cls: type["DataclassInstance"],
    given_values: Mapping[str, Any],
    *,
    origins: ProvenanceMap | None = None,
) -> tuple[dict[ConfigFieldPath, Any], ProvenanceMap]:
    """Compute the default values and their origins.

    Defaults are filled leaf by leaf; given values are not coerced or
    validated here, since dacite remains the constructor. The caller's
    provenance map is copied first.
    """
    recorded = ProvenanceMap(origins or {})
    defaults: dict[ConfigFieldPath, Any] = {}
    _resolve_dataclass_fields(
        config_cls,
        given_values,
        prefix=(),
        origins=recorded,
        defaults=defaults,
    )
    return defaults, recorded
