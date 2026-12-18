"""Convert Python values and dataclasses to plain JSON-compatible data.

No Cordage record or format knowledge: the module only maps values and
dataclasses to/from plain dict/list/str structures.
"""

import dataclasses
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from enum import Enum
from math import isfinite
from os import PathLike
from pathlib import Path
from typing import Any, cast

import dacite
import dacite.exceptions

import cordage.exceptions
from cordage.type_defs import ConfigClass
from cordage.utils.dict_io import read_dict_from_file, write_dict_to_file
from cordage.utils.log import logger

# Sentinel for values that must be omitted entirely (e.g. a result
# attribute that is not JSON-serializable at all).
DROPPED = object()

serialization_map: dict[type[Any], Callable[..., Any]] = {
    Path: str,
    datetime: datetime.isoformat,
    timedelta: lambda v: v.total_seconds(),
    # dacite casts enums by value, so store the value.
    Enum: lambda value: value.value,
}

deserialization_map: dict[type[Any], Callable[..., Any]] = {
    datetime: datetime.fromisoformat,
    timedelta: lambda v: timedelta(seconds=v),
}

types_to_cast: list[type[Any]] = [Path, float, bool, int, str, tuple, set, frozenset, Enum]


def from_dict(data_class: type[ConfigClass], data: Mapping, *, strict: bool = True) -> ConfigClass:
    config = dacite.Config(cast=types_to_cast, type_hooks=deserialization_map, strict=strict)
    try:
        return dacite.from_dict(data_class, data, config)
    except dacite.exceptions.WrongTypeError as e:
        msg = (
            f"Configuration incomplete: {e}.\n"
            f"Use '{e.field_path}' to specify the field via the command line or set the field in "
            "a configuration file."
        )
        raise cordage.exceptions.InvalidValueError(msg) from e

    except dacite.exceptions.MissingValueError as e:
        msg = (
            f"Configuration incomplete: {e}.\n"
            f"Use '{e.field_path}' to specify the field via the command line or set the field in "
            "a configuration file."
        )
        raise cordage.exceptions.MissingValueError(msg) from e

    except dacite.exceptions.DaciteError as e:
        msg = f"Configuration incorrect: {e}."
        raise cordage.exceptions.CordageError(msg) from e

    except ValueError as e:
        # dacite passes raw values to type casts (`int("x")` etc.) and
        # lets the resulting ValueError escape instead of a DaciteError.
        msg = f"Configuration incorrect: {e}"
        raise cordage.exceptions.InvalidValueError(msg) from e


def from_file(config_cls: type[ConfigClass], path: PathLike, **kwargs) -> ConfigClass:
    data: Mapping = read_dict_from_file(path)
    return from_dict(config_cls, data, **kwargs)


def _map_nested_value(value: Any, type_mapping: Mapping[type, Callable]) -> Any:
    """Serialize one value, descending into containers."""
    if isinstance(value, Mapping):
        return apply_nested_type_mapping(value, type_mapping)
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_map_nested_value(item, type_mapping) for item in value]
        if isinstance(value, (set, frozenset)):
            # Sets have no stable order; sort the serialized form for
            # reproducible manifests.
            return sorted(items, key=str)
        return items
    for t, func in type_mapping.items():
        if isinstance(value, t):
            return func(value)
    return value


def apply_nested_type_mapping(data: Mapping, type_mapping: Mapping[type, Callable]) -> dict:
    """Apply a type mapping to every leaf, including nested ones."""
    return {k: _map_nested_value(v, type_mapping) for k, v in data.items()}


def to_dict(data: ConfigClass | Mapping | Any) -> Any:
    """Represent a dataclass, mapping or scalar as JSON data."""
    mapping: Mapping

    if dataclasses.is_dataclass(data):
        data = cast(ConfigClass, data)

        mapping = dataclasses.asdict(data)
    elif isinstance(data, Mapping):
        mapping = cast(Mapping, data)
    else:
        return apply_nested_type_mapping({"value": data}, serialization_map)["value"]

    return apply_nested_type_mapping(mapping, serialization_map)


def to_file(dataclass_instance: Any, path: PathLike) -> None:
    """Write config to json, toml, or yaml file."""
    write_dict_to_file(path, to_dict(dataclass_instance))


def sanitize_plain_value(
    value: Any, path: str = "result", *, dropped: list[tuple[str, str]] | None = None
) -> Any:
    """Recursively drop anything not representable as a plain value.

    Dicts and lists are descended into; keys/items that cannot be
    serialized are removed, and a warning naming the offending path and
    type is logged for each dropped entry.

    Returns DROPPED if the top-level value itself must be omitted.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value

    if isinstance(value, float):
        if not isfinite(value):
            logger.warning("Dropping non-finite float at %s", path)
            if dropped is not None:
                dropped.append((path, "float"))
            return DROPPED
        return value

    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if not isinstance(key, str):
                logger.warning(
                    "Dropping non-string key %r at %s (type %s)", key, path, type(key).__name__
                )
                if dropped is not None:
                    dropped.append((f"{path}.{key!r}", type(key).__name__))
                continue
            sanitized = sanitize_plain_value(item, f"{path}.{key}", dropped=dropped)
            if sanitized is not DROPPED:
                out[key] = sanitized
        return out

    if isinstance(value, (list, tuple, set)):
        out = []
        for i, item in enumerate(value):
            sanitized = sanitize_plain_value(item, f"{path}[{i}]", dropped=dropped)
            if sanitized is not DROPPED:
                out.append(sanitized)
        return out

    logger.warning("Dropping non-serializable value at %s (type %s)", path, type(value).__name__)
    if dropped is not None:
        dropped.append((path, type(value).__name__))
    return DROPPED
