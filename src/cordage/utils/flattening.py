"""Flatten and unflatten config paths over nested dictionaries."""

from collections.abc import Generator, Iterable, Mapping
from typing import Any, Literal, overload

from cordage.exceptions import ConfigConflictError, PathParseError
from cordage.utils.field_path import ConfigFieldPath

_ABSENT = object()


def _path_parts(key: str | tuple[Any, ...]) -> tuple[Any, ...]:
    """Return the segments of a user key or an already-typed path."""
    if isinstance(key, str):
        return tuple(ConfigFieldPath.parse(key))
    return tuple(key)


def _path_text(parts: tuple[Any, ...]) -> str:
    """Format a path, falling back for untyped segments."""
    try:
        return ConfigFieldPath(parts).format()
    except PathParseError:
        return ".".join(str(part) for part in parts)


@overload
def _render_key(parts: tuple[Any, ...], sep: None) -> tuple[Any, ...]: ...


@overload
def _render_key(parts: tuple[Any, ...], sep: str) -> str: ...


def _render_key(parts: tuple[Any, ...], sep: str | None) -> str | tuple[Any, ...]:
    """Render flattened path segments in the requested form."""
    if sep is None:
        return parts
    if sep == ".":
        return _path_text(parts)
    return sep.join(str(part) for part in parts)


# no separator
@overload
def flattened_items(
    nested_dict: dict[Any, Any], *, sep: Literal[None] = None, prefix: tuple[Any, ...] = ()
) -> Generator[tuple[tuple[Any, ...], Any], None, None]: ...


# separator given
@overload
def flattened_items(
    nested_dict: dict[Any, Any], *, sep: str, prefix: tuple[Any, ...] = ()
) -> Generator[tuple[str, Any], None, None]: ...


def flattened_items(
    nested_dict: dict,
    *,
    sep: str | None = None,
    prefix: tuple[Any, ...] = (),
) -> Generator[tuple[str, Any] | tuple[tuple[Any, ...], Any], None, None]:
    """Iter over all items in a nested dictionary."""
    for k, v in nested_dict.items():
        flat_k: tuple[Any, ...] = (*prefix, *_path_parts(k))

        if isinstance(v, dict):
            for ik, iv in flattened_items(v, prefix=flat_k):
                if sep is None:
                    yield ik, iv
                else:
                    yield _render_key(ik, sep), iv
        elif sep is None:
            yield flat_k, v
        else:
            yield _render_key(flat_k, sep), v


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
    parts = _path_parts(key)
    if isinstance(key, str) and any(isinstance(part, int) for part in parts):
        msg = "Indexed user keys are not supported yet."
        raise ConfigConflictError(msg)
    full = (*prefix, *parts)
    label = key if isinstance(key, str) else _path_text(tuple(key))
    spelling = (*raw_prefix, label)
    path = _path_text(full)

    if full in seen:
        first = " -> ".join(seen[full])
        second = " -> ".join(spelling)
        msg = f"Key '{path}' is set more than once: as '{first}' and '{second}'."
        raise ConfigConflictError(msg)
    seen[full] = spelling

    node = target
    for i, part in enumerate(parts[:-1]):
        child = node.get(part, _ABSENT)
        if child is _ABSENT:
            child = {}
            node[part] = child
        elif not isinstance(child, dict):
            blocked = _path_text((*prefix, *parts[: i + 1]))
            msg = f"Cannot nest '{path}': a non-mapping value is at '{blocked}'."
            raise ConfigConflictError(msg)
        node = child

    leaf = parts[-1]
    existing = node.get(leaf, _ABSENT)
    if isinstance(value, Mapping):
        if existing is not _ABSENT and not isinstance(existing, dict):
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

    String keys use the config field path grammar; tuple keys are typed
    paths. A path may be set only once per source;
    duplicates and shape conflicts raise ConfigConflictError.

    Leaf values are kept by reference; callers must copy them when
    the result needs to be isolated from the input.
    """
    nested_dict: dict[Any, Any] = {}
    seen: dict[tuple[Any, ...], tuple[str, ...]] = {}

    for key, value in flat_items:
        _set_nested(nested_dict, key, value, seen=seen)

    return nested_dict
