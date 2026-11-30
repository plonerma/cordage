"""Helpers for working with nested dictionaries."""

import dataclasses
from collections.abc import Generator, Iterable, Mapping
from typing import (
    Any,
    Literal,
    overload,
)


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


def nested_update(target_dict: dict, update_dict: Mapping) -> dict:
    """Update a nested dictionary."""
    for k, v in update_dict.items():
        if isinstance(v, Mapping) and k in target_dict and isinstance(target_dict[k], dict):
            nested_update(target_dict[k], v)
        else:
            target_dict[k] = v

    return target_dict


def nest_items(flat_items: Iterable[tuple[str | tuple[Any, ...], Any]]) -> dict[str, Any]:
    """Unflatten a dict.

    If any keys contain '.', sub-dicts will be created.
    """
    nested_dict: dict[str, Any] = {}
    dicts_to_nest: list[str] = []

    for k, v in flat_items:
        k_tuple: tuple[Any, ...]
        if isinstance(k, tuple):
            k_tuple = k
        else:
            # if key is of the form "a.b", split into tuple
            k_tuple = tuple(k.split("."))

        prefix = k_tuple[0]
        remainder = k_tuple[1:]

        if len(remainder) == 0:
            nested_dict[prefix] = v

        else:
            if prefix not in nested_dict:
                nested_dict[prefix] = {}
                dicts_to_nest.append(prefix)

            nested_dict[prefix][remainder] = v

    for k in dicts_to_nest:
        nested_dict[k] = nest_items(nested_dict[k].items())

    return nested_dict


def get_nested_field(dataclass_instance: Any, field_name: str) -> Any:
    if not dataclasses.is_dataclass(dataclass_instance):
        msg = f"Expected a dataclass instance, got {dataclass_instance!r}"
        raise TypeError(msg)

    value = dataclass_instance

    for k in field_name.split("."):
        value = getattr(value, k)

    return value


def set_nested_field(dataclass_instance: Any, field_name: str, value: Any) -> None:
    *first_keys, last_key = field_name.split(".")

    obj = dataclass_instance
    for k in first_keys:
        obj = getattr(obj, k)

    setattr(obj, last_key, value)
