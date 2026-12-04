"""Helpers for working with nested dictionaries."""

import dataclasses
import warnings
from collections.abc import Generator, Iterable, Mapping
from typing import (
    Any,
    Literal,
    overload,
)

from cordage.exceptions import ConfigConflictError


# no separator
@overload
def flattened_items(
    nested_dict: dict[Any, Any], *, sep: Literal[None] = None, prefix: tuple[Any, ...] = ()
) -> Generator[tuple[tuple[Any, ...], Any], None, None]: ...


# separator given
@overload
def flattened_items(
    nested_dict: dict[Any, Any], *, sep: str, prefix: tuple[str, ...] = ()
) -> Generator[tuple[str, Any], None, None]: ...


def flattened_items(
    nested_dict: dict,
    *,
    sep: str | None = None,
    prefix: tuple[Any, ...] = (),
) -> Generator[tuple[str, Any] | tuple[tuple[Any, ...], Any], None, None]:
    """Iter over all items in a nested dictionary."""
    for k, v in nested_dict.items():
        flat_k: tuple = (
            *prefix,
            k,
        )

        if isinstance(v, dict):
            for ik, iv in flattened_items(v, prefix=flat_k):
                if sep is None:
                    yield ik, iv
                else:
                    yield sep.join(ik), iv
        elif sep is None:
            yield flat_k, v
        else:
            yield sep.join(flat_k), v


def _set_nested(
    target: dict[Any, Any],
    key: str | tuple[Any, ...],
    value: Any,
    *,
    seen: dict[tuple[Any, ...], tuple[str, ...]],
    prefix: tuple[Any, ...] = (),
    raw_prefix: tuple[str, ...] = (),
) -> None:
    """Place a value at its path; reject duplicates and conflicts."""
    parts: tuple[Any, ...] = key if isinstance(key, tuple) else tuple(str(key).split("."))
    full = (*prefix, *parts)
    label = ".".join(str(p) for p in key) if isinstance(key, tuple) else str(key)
    spelling = (*raw_prefix, label)
    path = ".".join(str(p) for p in full)

    if full in seen:
        first = " -> ".join(seen[full])
        second = " -> ".join(spelling)
        msg = f"Key '{path}' is set more than once: as '{first}' and '{second}'."
        raise ConfigConflictError(msg)
    seen[full] = spelling

    node = target
    for i, part in enumerate(parts[:-1]):
        child = node.get(part)
        if child is None:
            child = {}
            node[part] = child
        elif not isinstance(child, dict):
            blocked = ".".join(str(p) for p in (*prefix, *parts[: i + 1]))
            msg = f"Cannot nest '{path}': a non-mapping value is at '{blocked}'."
            raise ConfigConflictError(msg)
        node = child

    leaf = parts[-1]
    existing = node.get(leaf)
    if isinstance(value, Mapping):
        if existing is not None and not isinstance(existing, dict):
            msg = f"Cannot set '{path}' to a mapping: a scalar already exists there."
            raise ConfigConflictError(msg)
        container = existing if isinstance(existing, dict) else {}
        for sub_key, sub_value in value.items():
            _set_nested(container, sub_key, sub_value, seen=seen, prefix=full, raw_prefix=spelling)
        node[leaf] = container
    else:
        if isinstance(existing, dict):
            msg = f"Cannot set '{path}' to a scalar: a mapping already exists there."
            raise ConfigConflictError(msg)
        node[leaf] = value


def nest_items(flat_items: Iterable[tuple[str | tuple[Any, ...], Any]]) -> dict[str, Any]:
    """Unflatten dotted or tuple keys into a nested dictionary.

    Dots are path separators at every level, including inside
    mapping values. A path may be set only once per source;
    duplicates and shape conflicts raise ConfigConflictError.

    Leaf values are kept by reference; callers must copy them when
    the result needs to be isolated from the input.
    """
    nested_dict: dict[Any, Any] = {}
    seen: dict[tuple[Any, ...], tuple[str, ...]] = {}

    for key, value in flat_items:
        _set_nested(nested_dict, key, value, seen=seen)

    return nested_dict


def get_nested_field(dataclass_instance: Any, field_name: str) -> Any:
    """Return a nested attribute.

    Deprecated: access nested attributes directly instead.
    """
    warnings.warn(
        "get_nested_field() is deprecated; access nested attributes directly.",
        DeprecationWarning,
        stacklevel=2,
    )
    if not dataclasses.is_dataclass(dataclass_instance):
        msg = f"Expected a dataclass instance, got {dataclass_instance!r}"
        raise TypeError(msg)

    value = dataclass_instance

    for k in field_name.split("."):
        value = getattr(value, k)

    return value


def set_nested_field(dataclass_instance: Any, field_name: str, value: Any) -> None:
    """Set a nested attribute.

    Deprecated: assign nested attributes directly instead.
    """
    warnings.warn(
        "set_nested_field() is deprecated; assign nested attributes directly.",
        DeprecationWarning,
        stacklevel=2,
    )
    *first_keys, last_key = field_name.split(".")

    obj = dataclass_instance
    for k in first_keys:
        obj = getattr(obj, k)

    setattr(obj, last_key, value)
