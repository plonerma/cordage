"""Series planning: validation, expansion, and index filtering.

A *series spec* is either a list of per-trial config updates (each a
(possibly nested) dict), a dict mapping dotted keys to lists of values,
or None (a single trial).
"""

from collections.abc import Iterable, Iterator, Mapping
from copy import deepcopy
from itertools import chain, product
from typing import Any, Literal, overload

from cordage.exceptions import SeriesSpecError
from cordage.type_defs import TrialIndices, TrialIndicesEntry
from cordage.utils.nested import flattened_items, nest_items

# A series spec is a list of per-trial config updates, a (possibly
# nested) dict mapping keys to lists of values, or None.
SeriesSpec = list[dict] | dict[str, Any] | None


def normalize_series_spec(series_spec: SeriesSpec) -> SeriesSpec:
    """Nest dotted keys in list-style specs.

    ``[{"a.b": 1}]`` becomes ``[{"a": {"b": 1}}]``. Dict-style specs are
    returned unchanged.
    """
    if isinstance(series_spec, list):
        # Copy leaves: nest_items keeps values by reference.
        return [nest_items(flattened_items(deepcopy(update), sep=".")) for update in series_spec]
    return series_spec


def validate_series_spec(spec: Any) -> None:
    """Raise SeriesSpecError unless `spec` is a valid series spec."""
    if spec is None:
        return

    if isinstance(spec, list):
        for update in spec:
            if not isinstance(update, dict):
                msg = f"Series spec list entries must be dicts, got {update!r}."
                raise SeriesSpecError(msg)
        return

    if isinstance(spec, dict):
        if not _only_list_nodes(spec):
            msg = f"Invalid series specification: {spec}"
            raise SeriesSpecError(msg)
        return

    msg = f"Series spec must be a list, a dict, or None, got {type(spec).__name__}."
    raise SeriesSpecError(msg)


def validate_series_config(config: Mapping) -> None:
    """Validate cross-field constraints of the raw configuration."""
    if (
        config.get("series_skip", None) is not None
        and config.get("series_trial", None) is not None
    ):
        msg = "Only one of `series_skip` and `series_trial` should be used."
        raise SeriesSpecError(msg)


def _only_list_nodes(d: Mapping) -> bool:
    for value in d.values():
        if isinstance(value, dict):
            if not _only_list_nodes(value):
                return False
        elif not isinstance(value, list):
            return False
    return True


def iter_trial_updates(spec: SeriesSpec) -> Iterator[dict]:
    """Yield the per-trial configuration updates for a spec.

    An empty dict yields one update; an empty value list yields none.
    """
    if spec is None:
        yield {}
    elif isinstance(spec, list):
        yield from spec
    else:
        flattened = list(flattened_items(spec, sep="."))
        keys = [key for key, _ in flattened]
        values = [value for _, value in flattened]
        for update_values in product(*values):
            # Copy values so trials never share mutable leaves.
            yield nest_items(zip(keys, deepcopy(update_values), strict=False))


def num_trials(spec: SeriesSpec) -> int:
    if isinstance(spec, list):
        return len(spec)
    if isinstance(spec, dict):
        num_trials = 1
        for _, values in flattened_items(spec):
            num_trials *= len(values)
        return num_trials
    return 1


@overload
def changing_fields(spec: SeriesSpec, sep: Literal[None] = None) -> set[tuple[str, ...]]: ...


@overload
def changing_fields(spec: SeriesSpec, sep: str) -> set[str]: ...


def changing_fields(spec: SeriesSpec, sep: str | None = None) -> set[tuple[str, ...]] | set[str]:
    keys: set = set()

    if isinstance(spec, list):
        updates: Iterable[dict] = spec
    elif isinstance(spec, dict):
        updates = [spec]
    else:
        return keys

    for update in updates:
        for k, _ in flattened_items(update, sep=sep):
            keys.add(k)

    return keys


def validate_trial_indices(entries: TrialIndices | None, total: int) -> None:
    """Raise SeriesSpecError if any entry is out of range.

    Indices are 1-based. Open range ends (None) are allowed; explicit
    bounds and single indices must lie within [1, total].
    """
    if not entries:
        return

    for entry in entries:
        if isinstance(entry, int):
            _check_index(entry, total)
            continue

        start, end = entry

        if start is not None:
            _check_index(start, total)
        if end is not None:
            _check_index(end, total)
        if start is not None and end is not None and start > end:
            msg = f"Invalid trial index range {start}-{end}: start is greater than end."
            raise SeriesSpecError(msg)


def _check_index(index: int, total: int) -> None:
    if index < 1 or index > total:
        msg = f"Trial index {index} is out of range (the series has {total} trials)."
        raise SeriesSpecError(msg)


def effective_indices(entries: TrialIndices | None, total: int) -> list[int]:
    """Resolve 1-based trial indices into a deduplicated, ordered list.

    Indices are 1-based; ranges are inclusive and open ranges run to
    `total`. Raises SeriesSpecError for out-of-range entries.
    """
    if not entries:
        return list(range(1, total + 1))

    validate_trial_indices(entries, total)

    indices: list[Iterable[int]] = []

    entry: TrialIndicesEntry
    for entry in entries:
        if isinstance(entry, int):
            indices.append([entry])
        else:
            start, end = entry

            if start is None:
                # Indices start at 1
                start = 1

            if end is not None:
                # Ranges are inclusive
                end += 1

            indices.append(range(*slice(start, end).indices(total + 1)))

    # Deduplicate (maintaining the insertion order)
    return list(dict.fromkeys(chain.from_iterable(indices)))
