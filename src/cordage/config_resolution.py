"""Merge configuration-file data with parsed CLI arguments.

``load_config`` is the only filesystem step; ``merge_config`` is pure
and works on plain dictionaries.
"""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from os import PathLike
from pathlib import Path
from typing import Any

from cordage.exceptions import ConfigConflictError
from cordage.series_spec import SeriesSpec
from cordage.settings import Settings
from cordage.type_defs import TrialIndices
from cordage.utils.dict_io import read_dict_from_file
from cordage.utils.nested import nest_items, nested_update
from cordage.utils.provenance import Origin, ProvenanceMap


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

    reserved_keys = settings.reserved_keys()
    origins = ProvenanceMap()
    merged: dict[str, Any] = {}
    for path, data in files:
        nested_data = nest_items(data.items())
        origins.add(
            nested_data,
            Origin(kind="file", source=Path(path)),
            ignore=reserved_keys,
        )
        nested_update(merged, nested_data)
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
    reserved_keys = settings.reserved_keys()
    origins = ProvenanceMap(file_origins or {})

    cli_comment: str | None = None
    output_dir: Path | None = None
    if not settings.config_only:
        cli_comment = cli_data.pop(settings._experiment_comment_key, None)
        output_dir = cli_data.pop(settings._output_dir_key, None)

    cli_data = nest_items(cli_data.items())

    series_spec: SeriesSpec = None
    file_comment: str | None = None
    if file_data is not None:
        file_data = nest_items(deepcopy(file_data).items())
        series_spec = file_data.pop(settings._series_spec_key, None)
        nested_update(file_data, cli_data)
        base_config = file_data
        if not settings.config_only:
            file_comment = base_config.pop(settings._experiment_comment_key, None)
    else:
        base_config = cli_data

    trial_indices = base_config.pop(settings._trial_indices_key, None)

    origins.add(cli_data, Origin(kind="cli"), ignore=reserved_keys)

    if settings.overlap_error:
        summary = origins.overlaps_summary()
        if summary:
            msg = f"Config fields set by more than one source: {summary}"
            raise ConfigConflictError(msg)

    return RunInputs(
        base_config=base_config,
        series_spec=series_spec,
        trial_indices=trial_indices,
        output_dir=output_dir,
        cli_comment=cli_comment,
        file_comment=file_comment,
        origins=origins,
    )


def combine_comments(file_comment: str | None, cli_comment: str | None) -> str:
    """Combine a comment from the config file with one from the CLI."""
    if cli_comment is not None and file_comment is not None:
        return file_comment + "\n\n" + cli_comment
    return file_comment or cli_comment or ""
