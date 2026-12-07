import dataclasses
import sys
import typing
from pathlib import Path
from typing import Any, NamedTuple

if typing.TYPE_CHECKING:
    from _typeshed import DataclassInstance


class UnresolvedAnnotation(NamedTuple):
    """One annotation that could not be evaluated, and why."""

    annotation: Any
    error: Exception


def config_output_dir_type(
    config_cls: type["DataclassInstance"], param_name_output_dir: str
) -> type[str] | type[Path] | None:
    hints, failures = resolve_type_annotations(config_cls)
    if param_name_output_dir in failures:
        failure = failures[param_name_output_dir]
        msg = (
            f"Cannot resolve the annotation of `{param_name_output_dir}` "
            f"({failure.annotation!r}): {failure.error}."
        )
        raise TypeError(msg)
    if param_name_output_dir not in hints:
        return None
    annotation = hints[param_name_output_dir]
    if annotation in (str, Path):
        return annotation
    msg = f"You must annotate `output_dir` as str or Path: got {annotation!r}."
    raise TypeError(msg)


def _raw_annotations(owner: Any) -> dict[str, Any]:
    if dataclasses.is_dataclass(owner):
        raw = {f.name: f.type for f in dataclasses.fields(owner)}
        # fields() omits InitVars; include them for resolution.
        for name, annotation in getattr(owner, "__annotations__", {}).items():
            if name in raw or "ClassVar" in str(annotation):
                continue
            if typing.get_origin(annotation) is dataclasses.InitVar or "InitVar" in str(
                annotation
            ):
                raw[name] = annotation
        return raw
    else:
        return dict(getattr(owner, "__annotations__", {}))


_RESOLUTION_ERRORS = (NameError, TypeError, SyntaxError, AttributeError)


def resolve_type_annotations(
    owner: Any, *, include_extras: bool = False
) -> tuple[dict[str, Any], dict[str, UnresolvedAnnotation]]:
    """Resolve (possibly string) annotations.

    Returns a pair of maps: name -> resolved annotation (real classes or
    typing constructs such as Literal or list[str]), and name -> the raw
    annotation plus the error for names that could not be resolved. With
    `include_extras`, Annotated metadata is preserved.
    """
    module = sys.modules.get(getattr(owner, "__module__", ""), None)
    globalns = dict(vars(module)) if module is not None else {}
    localns = {owner.__name__: owner} if isinstance(owner, type) else {}
    raw = _raw_annotations(owner)

    def resolve(fields: dict[str, Any]) -> dict[str, Any]:
        dummy = type("_AnnotationDummy", (), {"__annotations__": fields})
        return typing.get_type_hints(
            dummy, globalns=globalns, localns=localns, include_extras=include_extras
        )

    try:
        return resolve(raw), {}
    except _RESOLUTION_ERRORS:
        # partial resolution failure: resolve only what can be resolved
        hints: dict[str, Any] = {}
        failures: dict[str, UnresolvedAnnotation] = {}

        for name, annotation in raw.items():
            try:
                hints[name] = resolve({name: annotation})[name]
            except _RESOLUTION_ERRORS as error:
                failures[name] = UnresolvedAnnotation(annotation, error)

        return hints, failures
