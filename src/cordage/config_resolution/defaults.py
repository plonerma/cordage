"""Resolve dataclass defaults and their provenance."""

import dataclasses
from collections.abc import Mapping
from types import UnionType
from typing import TYPE_CHECKING, Annotated, Any, Union, cast, get_args, get_origin

from cordage.utils.field_path import ConfigFieldPath, ConfigFieldPathLike
from cordage.utils.log import logger
from cordage.utils.provenance import UNCAPTURED, DefaultMechanism, Origin, ProvenanceNode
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


def _uncapturable_union(annotation: Any) -> bool:
    """Whether a scalar branch precedes a dataclass branch."""
    branches = [arg for arg in _accepted_types(annotation) if arg is not type(None)]
    dataclass_positions = [
        index for index, arg in enumerate(branches) if dataclasses.is_dataclass(arg)
    ]
    return bool(dataclass_positions) and dataclass_positions[0] != 0


def _default_origin(
    declaring_cls: type["DataclassInstance"],
    field_name: str,
    mechanism: DefaultMechanism | None = None,
) -> Origin:
    """Describe which dataclass field declared a recorded default."""
    return Origin.default(declaring_cls, field_name, mechanism)


def _record_nested_defaults_for_given_value(
    annotation: Any,
    given_value: Any,
    *,
    prefix: ConfigFieldPathLike,
    provenance: ProvenanceNode,
    declaring_cls: type["DataclassInstance"],
    field_name: str,
) -> None:
    """Record defaults for fields missing from a given nested value."""
    if _uncapturable_union(annotation):
        provenance.record_default(
            prefix, UNCAPTURED, origin=_default_origin(declaring_cls, field_name)
        )
        return
    annotation = _unwrap_annotation(annotation)

    if dataclasses.is_dataclass(annotation):
        if isinstance(given_value, Mapping):
            _resolve_dataclass_fields(
                annotation, given_value, prefix=prefix, provenance=provenance
            )
        return

    args = get_args(annotation)
    origin = get_origin(annotation)

    if origin in (list, set, frozenset, tuple) and isinstance(
        given_value, (list, tuple, set, frozenset)
    ):
        item_type = next((arg for arg in args if dataclasses.is_dataclass(arg)), Any)
        for index, item in enumerate(given_value):
            _record_nested_defaults_for_given_value(
                item_type,
                item,
                prefix=(*prefix, index),
                provenance=provenance,
                declaring_cls=declaring_cls,
                field_name=field_name,
            )
        return

    if origin is dict and isinstance(given_value, Mapping):
        value_type = args[1] if len(args) > 1 else Any
        for key, item in given_value.items():
            if isinstance(key, str):
                _record_nested_defaults_for_given_value(
                    value_type,
                    item,
                    prefix=(*prefix, key),
                    provenance=provenance,
                    declaring_cls=declaring_cls,
                    field_name=field_name,
                )


def _record_field_default(
    spec: dataclasses.Field[Any],
    hint: Any,
    path: ConfigFieldPath,
    *,
    provenance: ProvenanceNode,
    declaring_cls: type["DataclassInstance"],
) -> None:
    """Record how one absent field receives its default."""
    default = spec.default
    factory = spec.default_factory
    if _uncapturable_union(hint):
        provenance.record_default(
            path, UNCAPTURED, origin=_default_origin(declaring_cls, spec.name)
        )
        return
    if default is not dataclasses.MISSING:
        if any(dataclasses.is_dataclass(t) for t in _accepted_types(hint)) and (
            isinstance(default, Mapping) or dataclasses.is_dataclass(default)
        ):
            provenance.record_default(
                path, UNCAPTURED, origin=_default_origin(declaring_cls, spec.name, "literal")
            )
        else:
            provenance.record_default(
                path, default, origin=_default_origin(declaring_cls, spec.name, "literal")
            )
        return

    if dataclasses.is_dataclass(factory) and factory in _accepted_types(hint):
        _resolve_dataclass_fields(
            cast("type[DataclassInstance]", factory), {}, prefix=path, provenance=provenance
        )
    elif factory in (list, dict, set, frozenset, tuple):
        provenance.record_default(
            path, factory(), origin=_default_origin(declaring_cls, spec.name, "factory")
        )
    elif factory is not dataclasses.MISSING:
        provenance.record_default(
            path, UNCAPTURED, origin=_default_origin(declaring_cls, spec.name, "factory")
        )
    # Required fields are left for dacite to reject.


def _record_initvar_default(
    cls: type["DataclassInstance"],
    name: str,
    path: ConfigFieldPath,
    *,
    provenance: ProvenanceNode,
) -> None:
    """Record one absent InitVar's class-attribute default."""
    default = getattr(cls, name, dataclasses.MISSING)
    if default is not dataclasses.MISSING:
        provenance.record_default(path, default, origin=_default_origin(cls, name, "initvar"))


def _resolve_dataclass_fields(
    cls: type["DataclassInstance"],
    given_values: Mapping[str, Any],
    *,
    prefix: ConfigFieldPathLike,
    provenance: ProvenanceNode,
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

    all_hints = {**hints, **{name: f.annotation for name, f in failures.items()}}

    for spec in dataclasses.fields(cls):
        if not spec.init:
            continue
        hint = all_hints.get(spec.name, spec.type)
        path = ConfigFieldPath((*prefix, spec.name))
        if spec.name in given_values:
            _record_nested_defaults_for_given_value(
                hint,
                given_values[spec.name],
                prefix=path,
                provenance=provenance,
                declaring_cls=cls,
                field_name=spec.name,
            )
        else:
            _record_field_default(spec, hint, path, provenance=provenance, declaring_cls=cls)

    field_names = {spec.name for spec in dataclasses.fields(cls)}
    for name, hint in all_hints.items():
        if name in field_names:
            continue
        path = ConfigFieldPath((*prefix, name))
        if name in given_values:
            _record_nested_defaults_for_given_value(
                hint,
                given_values[name],
                prefix=path,
                provenance=provenance,
                declaring_cls=cls,
                field_name=name,
            )
        else:
            _record_initvar_default(cls, name, path, provenance=provenance)


def resolve_defaults_with_provenance(
    config_cls: type["DataclassInstance"],
    given_values: Mapping[str, Any],
    *,
    provenance: ProvenanceNode | None = None,
) -> ProvenanceNode:
    """Add recorded and unrecorded defaults to the provenance."""
    if provenance is None:
        provenance = ProvenanceNode.mapping()
    _resolve_dataclass_fields(config_cls, given_values, prefix=(), provenance=provenance)
    return provenance
