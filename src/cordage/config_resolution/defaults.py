"""Resolve dataclass defaults and their origins for a run."""

import dataclasses
from collections.abc import Mapping
from types import UnionType
from typing import TYPE_CHECKING, Annotated, Any, Union, cast, get_args, get_origin

from cordage.utils.field_path import ConfigFieldPath, ConfigFieldPathLike
from cordage.utils.log import logger
from cordage.utils.provenance import ProvenanceMap
from cordage.utils.type_resolution import resolve_type_annotations

if TYPE_CHECKING:
    from _typeshed import DataclassInstance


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
    hints, failures = resolve_type_annotations(cls, include_extras=True)

    for name, failure in failures.items():
        path = ConfigFieldPath((*prefix, name))
        logger.warning(
            "cannot resolve annotation at %s: %r (%s); defaults/provenance may be incomplete",
            path,
            failure.annotation,
            failure.error,
        )

    # Failed annotations fall back to their raw form; the warnings above
    # record that the resulting defaults and provenance are best-effort.
    all_hints = {**hints, **{name: f.annotation for name, f in failures.items()}}

    for spec in dataclasses.fields(cls):
        if not spec.init:
            continue
        hint = all_hints.get(spec.name, spec.type)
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
    for name, hint in all_hints.items():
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
