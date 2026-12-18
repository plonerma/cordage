"""Tests for the spec-based resolution walk and its provenance."""

from dataclasses import InitVar, dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, ClassVar, Optional, Union, cast

import cordage
from cordage.config_resolution import resolve_defaults_with_provenance
from cordage.utils.log import logger
from cordage.utils.plain_value_conversion import from_dict
from cordage.utils.provenance import UNCAPTURED, Captured, Origin, ProvenanceNode

# A module-level alias named like a ClassVar, but an ordinary type.
ClassVarValue = float


def resolve(cls, given, *, provenance=None) -> ProvenanceNode:
    """Resolve defaults with provenance."""
    return resolve_defaults_with_provenance(cls, given, provenance=provenance)


def recorded_defaults(provenance: ProvenanceNode) -> dict[tuple[Any, ...], Any]:
    """Return the recorded defaults as a plain dict."""
    return {tuple(path): value for path, value in provenance.recorded_defaults()}


def default_origin(cls: Any, name: str, mechanism: Any = None) -> Origin:
    """Build the origin expected for a field's recorded default."""
    return Origin.default(cls, name, mechanism)


def test_default_is_recorded_only_for_absent_fields():
    @dataclass
    class Config:
        a: int = 1
        b: str = "test"

    file_origin = Origin.file("config.json")
    provenance = ProvenanceNode.mapping()
    provenance.record_source(("a",), 5, file_origin)

    recorded = resolve(Config, {"a": 5}, provenance=provenance)

    assert recorded_defaults(recorded) == {("b",): "test"}
    assert recorded[("a",)].origins == (file_origin,)
    assert recorded[("b",)].default == Captured("test")
    assert recorded[("b",)].origins == (default_origin(Config, "b", "literal"),)


def test_dataclass_factory_is_walked_without_instantiation():
    @dataclass
    class Inner:
        x: int = 1
        label: str = "inner"

    @dataclass
    class Outer:
        inner: Inner = field(default_factory=Inner)

    provenance = resolve(Outer, {})

    assert recorded_defaults(provenance) == {("inner", "x"): 1, ("inner", "label"): "inner"}
    assert provenance[("inner", "x")].default == Captured(1)
    assert provenance[("inner", "label")].default == Captured("inner")
    assert provenance[("inner", "x")].origins == (default_origin(Inner, "x", "literal"),)
    assert provenance[("inner", "label")].origins == (default_origin(Inner, "label", "literal"),)


def test_plain_dataclass_default_is_uncaptured():
    @dataclass(frozen=True)
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        inner: Inner = Inner(a=2)
        other: int = 3

    provenance = resolve(Config, {})

    assert recorded_defaults(provenance) == {("other",): 3}
    assert provenance[("inner",)].default is UNCAPTURED
    assert provenance[("inner",)].origins == (default_origin(Config, "inner", "literal"),)


def test_plain_mapping_default_for_dataclass_is_uncaptured():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        inner: Inner = field(default=cast(Any, MappingProxyType({"a": 2})))

    provenance = resolve(Config, {})

    assert recorded_defaults(provenance) == {}
    assert provenance[("inner",)].default is UNCAPTURED
    assert provenance[("inner",)].origins == (default_origin(Config, "inner", "literal"),)


def test_optional_and_union_dataclass_factories_are_walked():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        maybe: Inner | None = field(default_factory=Inner)
        either: Inner | str = field(default_factory=Inner)

    provenance = resolve(Config, {})

    assert recorded_defaults(provenance) == {("maybe", "a"): 1, ("either", "a"): 1}
    assert provenance[("maybe", "a")].default == Captured(1)
    assert provenance[("maybe", "a")].origins == (default_origin(Inner, "a", "literal"),)
    assert provenance[("either", "a")].origins == (default_origin(Inner, "a", "literal"),)


def test_typing_union_dataclass_factory_is_walked():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        maybe: Optional[Inner] = field(default_factory=Inner)  # noqa: UP045
        either: Union[Inner, str] = field(default_factory=Inner)  # noqa: UP007

    provenance = resolve(Config, {})
    assert recorded_defaults(provenance) == {("maybe", "a"): 1, ("either", "a"): 1}
    assert provenance[("either", "a")].origins == (default_origin(Inner, "a", "literal"),)


def test_unaccepted_dataclass_factory_is_uncaptured():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Other:
        b: int = 2

    @dataclass
    class Config:
        inner: Inner = field(default_factory=cast(Any, Other))

    provenance = resolve(Config, {})

    assert recorded_defaults(provenance) == {}
    assert provenance[("inner",)].default is UNCAPTURED
    assert provenance[("inner",)].origins == (default_origin(Config, "inner", "factory"),)


def test_given_partial_mapping_records_missing_defaults():
    @dataclass
    class Inner:
        a: int = 1
        b: str = "inner"

    @dataclass
    class Config:
        inner: Inner = field(default_factory=Inner)

    provenance = resolve(Config, {"inner": {"b": "given"}})

    assert recorded_defaults(provenance) == {("inner", "a"): 1}
    assert provenance[("inner", "a")].default == Captured(1)
    # Inner declares the default, not the outer config field.
    assert provenance[("inner", "a")].origins == (default_origin(Inner, "a", "literal"),)


def test_given_mapping_defaults_include_the_dict_key():
    @dataclass
    class Inner:
        a: int = 1
        b: str = "inner"

    @dataclass
    class Config:
        by_key: dict[str, Inner] = field(default_factory=dict)

    provenance = resolve(Config, {"by_key": {"k": {"a": 5}}})

    assert recorded_defaults(provenance) == {("by_key", "k", "b"): "inner"}
    assert provenance[("by_key", "k", "b")].origins == (default_origin(Inner, "b", "literal"),)


def test_given_nested_mapping_defaults_include_all_keys():
    @dataclass
    class Inner:
        a: int = 1
        b: str = "inner"

    @dataclass
    class Config:
        by_key: dict[str, dict[str, Inner]] = field(default_factory=dict)

    provenance = resolve(Config, {"by_key": {"outer": {"inner": {"a": 5}}}})

    assert recorded_defaults(provenance) == {("by_key", "outer", "inner", "b"): "inner"}


def test_given_non_string_dict_keys_are_skipped():
    """Only string mapping keys can be recorded."""

    @dataclass
    class Inner:
        a: int = 1
        b: str = "inner"

    @dataclass
    class Config:
        by_key: dict[int, Inner] = field(default_factory=dict)

    provenance = resolve(Config, {"by_key": {1: {"a": 5}}})

    assert recorded_defaults(provenance) == {}


def test_scalar_first_union_default_is_unrecorded():
    """A scalar-first union cannot replay its dataclass defaults."""

    @dataclass
    class Inner:
        a: int = 1
        b: str = "inner"

    @dataclass
    class Config:
        modern: str | Inner = field(default_factory=Inner)
        legacy: Union[str, Inner] = field(default_factory=Inner)  # noqa: UP007

    provenance = resolve(Config, {"modern": {"b": "x"}, "legacy": {"b": "y"}})

    assert recorded_defaults(provenance) == {}
    assert provenance[("modern",)].default is UNCAPTURED
    assert provenance[("legacy",)].default is UNCAPTURED
    # A scalar-first union has no default expression to name.
    assert provenance[("modern",)].origins == (default_origin(Config, "modern"),)
    assert provenance[("legacy",)].origins == (default_origin(Config, "legacy"),)


def test_collection_factory_defaults():
    @dataclass
    class Config:
        items: list[int] = field(default_factory=list)
        mapping: dict[str, int] = field(default_factory=dict)

    provenance = resolve(Config, {})

    assert recorded_defaults(provenance) == {("items",): [], ("mapping",): {}}
    assert provenance[("items",)].default == Captured([])
    assert provenance[("items",)].origins == (default_origin(Config, "items", "factory"),)
    assert provenance[("mapping",)].origins == (default_origin(Config, "mapping", "factory"),)


def test_opaque_factory_is_uncaptured():
    @dataclass
    class Inner:
        x: int = 1

    @dataclass
    class Config:
        inner: Inner = field(default_factory=lambda: Inner(x=9))
        other: int = 2

    provenance = resolve(Config, {})

    assert recorded_defaults(provenance) == {("other",): 2}
    assert provenance[("inner",)].default is UNCAPTURED
    assert provenance[("inner",)].origins == (default_origin(Config, "inner", "factory"),)


def test_initvar_default_is_included():
    @dataclass
    class Config:
        scale: InitVar[float] = 2.0
        value: float = 1.0

    provenance = resolve(Config, {})
    assert recorded_defaults(provenance) == {("scale",): 2.0, ("value",): 1.0}
    assert provenance[("scale",)].origins == (default_origin(Config, "scale", "initvar"),)


def test_classvar_is_not_treated_as_a_config_field():
    """A ClassVar is excluded even when quoted."""

    @dataclass
    class Config:
        counter: "ClassVar[int]" = 0
        value: int = 1

    provenance = resolve(Config, {})

    assert recorded_defaults(provenance) == {("value",): 1}
    assert provenance.node_at(("counter",)) is None


def test_initvar_with_classvar_named_alias_is_included():
    """InitVars are classified from the resolved annotation."""

    @dataclass
    class Config:
        scale: "InitVar[ClassVarValue]" = 2.0
        value: float = 1.0

    provenance = resolve(Config, {})

    assert recorded_defaults(provenance) == {("scale",): 2.0, ("value",): 1.0}
    assert provenance[("scale",)].origins == (default_origin(Config, "scale", "initvar"),)


def test_annotated_metadata_does_not_change_resolution():
    @dataclass
    class Config:
        a: Annotated[int, "meta"] = 1

    assert recorded_defaults(resolve(Config, {})) == {("a",): 1}


def test_resolved_config_reconstructs_directly():
    @dataclass
    class Config:
        a: int = 1
        b: str = "test"

    values = {path[0]: value for path, value in recorded_defaults(resolve(Config, {})).items()}
    assert from_dict(Config, values) == Config()


def test_default_does_not_prune_existing_subtree():
    @dataclass
    class Inner:
        a: int = 1

    def make_inner() -> Inner:
        return Inner()

    @dataclass
    class Config:
        inner: Inner = field(default_factory=make_inner)

    file_origin = Origin.file("config.json")
    provenance = ProvenanceNode.mapping()
    provenance.record_source(("inner", "b"), 2, file_origin)

    recorded = resolve(Config, {}, provenance=provenance)

    assert recorded[("inner", "b")].origins == (file_origin,)
    assert recorded[("inner",)].default is UNCAPTURED
    assert recorded[("inner",)].origins == (default_origin(Config, "inner", "factory"),)


def test_default_does_not_create_false_overlap():
    @dataclass
    class Config:
        output_dir: str = field(default_factory=lambda: ".")

    generated = Origin(kind="generated")
    provenance = ProvenanceNode.mapping()
    provenance.record_source(("output_dir",), "results", generated)

    recorded = resolve(Config, {}, provenance=provenance)

    assert recorded[("output_dir",)].origins == (generated,)
    assert recorded[("output_dir",)].default is None
    recorded.check_overlaps(error=True)


def test_empty_collection_default_coexists_with_source_child():
    @dataclass
    class Config:
        items: list[int] = field(default_factory=list)

    provenance = ProvenanceNode.mapping()
    provenance.record_source(("items", "extra"), 1, Origin(kind="cli"))

    recorded = resolve(Config, {}, provenance=provenance)

    assert recorded_defaults(recorded) == {("items",): []}
    assert recorded[("items",)].origins == (default_origin(Config, "items", "factory"),)
    assert recorded[("items", "extra")].origins == (Origin(kind="cli"),)


def test_config_flags(settings):
    @dataclass
    class Config:
        a: int = 1
        output_dir: Path = Path(".")

    def func(config: Config):
        pass

    experiment = cordage.run(func, args=[], settings=settings)
    manifest = experiment.manifest

    given = manifest.config(include_defaults=False)
    assert "a" not in given
    assert "output_dir" not in given

    full = manifest.config()
    assert full["a"] == 1
    assert "output_dir" not in full

    typed = manifest.typed_config(Config)
    assert typed.output_dir == manifest.output_dir

    @dataclass
    class WithoutOutputDir:
        a: int = 1

    assert manifest.typed_config(WithoutOutputDir).a == 1


def test_uncaptured_default_warns_only_with_defaults(settings, monkeypatch):
    @dataclass
    class Inner:
        x: int = 1

    @dataclass
    class Config:
        inner: Inner = field(default_factory=lambda: Inner(x=9))
        a: int = 2

    def func(config: Config):
        pass

    experiment = cordage.run(func, args=[], settings=settings)
    warnings: list[str] = []

    def record_warning(message, *args):
        warnings.append(message % args if args else message)

    monkeypatch.setattr(logger, "warning", record_warning)

    experiment.manifest.config(include_defaults=False)
    assert not any("default factory" in warning for warning in warnings)

    experiment.manifest.config(include_defaults=True)
    assert any("default factory" in warning for warning in warnings)
