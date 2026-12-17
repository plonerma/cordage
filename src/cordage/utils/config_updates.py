"""Apply config field paths to plain config data."""

from collections.abc import Iterable, Mapping
from typing import Any

from cordage.exceptions import ConfigConflictError
from cordage.utils.field_path import ConfigFieldPath, ConfigFieldPathLike

_ABSENT = object()


def _follow_config_path_token(node: Any, token: str | int) -> Any:
    """Follow one config path token, creating missing mapping nodes."""
    if isinstance(token, str):
        if not isinstance(node, dict):
            msg = f"Cannot navigate '{token}' into a non-mapping config value."
            raise ConfigConflictError(msg)
        child = node.get(token, _ABSENT)
        if child is _ABSENT:
            child = {}
            node[token] = child
        if not isinstance(child, (dict, list)):
            msg = f"Cannot navigate '{token}': a scalar value is in the way."
            raise ConfigConflictError(msg)
        return child
    if not isinstance(node, list) or token < 0 or token >= len(node):
        msg = f"Invalid sequence index {token} in a config path."
        raise ConfigConflictError(msg)
    return node[token]


def _assign_mapping_value(node: dict[str, Any], token: str, value: Any) -> None:
    """Set one mapping key, deep-merging a supplied mapping value."""
    existing = node.get(token, _ABSENT)
    if isinstance(value, Mapping):
        target = existing if isinstance(existing, dict) else {}
        for key, item in value.items():
            if isinstance(key, str):
                _assign_mapping_value(target, key, item)
        node[token] = target
    else:
        node[token] = value


def _assign_sequence_value(node: list[Any], token: int, value: Any) -> None:
    """Set one sequence element, deep-merging a mapping value."""
    if token < 0 or token >= len(node):
        msg = f"Invalid sequence index {token} in a config path."
        raise ConfigConflictError(msg)
    if isinstance(value, Mapping):
        existing = node[token]
        if not isinstance(existing, dict):
            msg = f"Cannot merge a mapping into config index {token}."
            raise ConfigConflictError(msg)
        for key, item in value.items():
            if isinstance(key, str):
                _assign_mapping_value(existing, key, item)
    else:
        node[token] = value


def apply_updates(
    config: dict[str, Any],
    updates: Iterable[tuple[ConfigFieldPathLike, Any]],
) -> None:
    """Apply structural path updates to a config value dictionary."""
    for path, value in updates:
        tokens = tuple(ConfigFieldPath(path))
        if not tokens:
            continue
        node: Any = config
        for token in tokens[:-1]:
            node = _follow_config_path_token(node, token)
        token = tokens[-1]
        if isinstance(token, str):
            if not isinstance(node, dict):
                msg = f"Cannot set '{token}' on a non-mapping config value."
                raise ConfigConflictError(msg)
            _assign_mapping_value(node, token, value)
        else:
            if not isinstance(node, list):
                msg = f"Cannot set index {token} on a non-sequence config value."
                raise ConfigConflictError(msg)
            _assign_sequence_value(node, token, value)


def apply_default_updates(
    config: dict[str, Any],
    defaults: Iterable[tuple[ConfigFieldPathLike, Any]],
) -> None:
    """Fill missing config values from recorded defaults."""
    for path, value in defaults:
        tokens = tuple(ConfigFieldPath(path))
        if not tokens:
            continue
        node: Any = config
        for token in tokens[:-1]:
            node = _follow_config_path_token(node, token)
        token = tokens[-1]
        if isinstance(token, str):
            if not isinstance(node, dict):
                msg = f"Cannot apply default at '{token}': a non-mapping value is there."
                raise ConfigConflictError(msg)
            if token not in node:
                node[token] = value
            elif isinstance(value, Mapping) and isinstance(node[token], dict):
                apply_default_updates(
                    node[token],
                    [((key,), item) for key, item in value.items() if isinstance(key, str)],
                )
        else:
            if not isinstance(node, list):
                msg = f"Cannot apply default at index {token}: a non-sequence value is there."
                raise ConfigConflictError(msg)
            if token < len(node) and not isinstance(node[token], (dict, list)):
                continue
            while len(node) <= token:
                node.append(None)
            if node[token] is None:
                node[token] = value
