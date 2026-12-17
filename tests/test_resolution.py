"""Tests for the spec-based resolution walk and its provenance."""

from dataclasses import InitVar, dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, Optional, Union, cast

import cordage
from cordage.config_resolution import resolve_defaults_into_tree
from cordage.utils.log import logger
from cordage.utils.provenance import UNCAPTURED, Captured, Origin, ProvenanceNode
from cordage.utils.serialization import from_dict


def resolve(cls, given, *, tree=None) -> ProvenanceNode:
    """Resolve defaults into a tree."""
    return resolve_defaults_into_tree(cls, given, tree=tree)


def captured(tree: ProvenanceNode) -> dict[tuple[Any, ...], Any]:
    """Return the captured defaults of a tree as a plain dict."""
    return {tuple(path): value for path, value in tree.captured_defaults()}


def test_default_is_recorded_only_for_absent_fields():
    @dataclass
    class Config:
        a: int = 1
        b: str = "test"

    file_origin = Origin(kind="file", source=Path("config.json"))
    tree = ProvenanceNode.mapping()
    tree.assign_source(("a",), 5, file_origin)

    recorded = resolve(Config, {"a": 5}, tree=tree)

    assert captured(recorded) == {("b",): "test"}
    assert recorded[("a",)].origins == (file_origin,)
    assert recorded[("b",)].default == Captured("test")


def test_dataclass_factory_is_walked_without_instantiation():
    @dataclass
    class Inner:
        x: int = 1
        label: str = "inner"

    @dataclass
    class Outer:
        inner: Inner = field(default_factory=Inner)

    tree = resolve(Outer, {})

    assert captured(tree) == {("inner", "x"): 1, ("inner", "label"): "inner"}
    assert tree[("inner", "x")].default == Captured(1)
    assert tree[("inner", "label")].default == Captured("inner")


def test_plain_dataclass_default_is_uncaptured():
    @dataclass(frozen=True)
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        inner: Inner = Inner(a=2)
        other: int = 3

    tree = resolve(Config, {})

    assert captured(tree) == {("other",): 3}
    assert tree[("inner",)].default is UNCAPTURED


def test_plain_mapping_default_for_dataclass_is_uncaptured():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        inner: Inner = field(default=cast(Any, MappingProxyType({"a": 2})))

    tree = resolve(Config, {})

    assert captured(tree) == {}
    assert tree[("inner",)].default is UNCAPTURED


def test_optional_and_union_dataclass_factories_are_walked():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        maybe: Inner | None = field(default_factory=Inner)
        either: Inner | str = field(default_factory=Inner)

    tree = resolve(Config, {})

    assert captured(tree) == {("maybe", "a"): 1, ("either", "a"): 1}
    assert tree[("maybe", "a")].default == Captured(1)


def test_typing_union_dataclass_factory_is_walked():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        maybe: Optional[Inner] = field(default_factory=Inner)  # noqa: UP045
        either: Union[Inner, str] = field(default_factory=Inner)  # noqa: UP007

    assert captured(resolve(Config, {})) == {("maybe", "a"): 1, ("either", "a"): 1}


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

    tree = resolve(Config, {})

    assert captured(tree) == {}
    assert tree[("inner",)].default is UNCAPTURED


def test_given_partial_mapping_records_missing_defaults():
    @dataclass
    class Inner:
        a: int = 1
        b: str = "inner"

    @dataclass
    class Config:
        inner: Inner = field(default_factory=Inner)

    tree = resolve(Config, {"inner": {"b": "given"}})

    assert captured(tree) == {("inner", "a"): 1}
    assert tree[("inner", "a")].default == Captured(1)


def test_scalar_first_union_default_is_uncaptured():
    """A scalar-first union cannot replay its dataclass defaults."""

    @dataclass
    class Inner:
        a: int = 1
        b: str = "inner"

    @dataclass
    class Config:
        modern: str | Inner = field(default_factory=Inner)
        legacy: Union[str, Inner] = field(default_factory=Inner)  # noqa: UP007

    tree = resolve(Config, {"modern": {"b": "x"}, "legacy": {"b": "y"}})

    assert captured(tree) == {}
    assert tree[("modern",)].default is UNCAPTURED
    assert tree[("legacy",)].default is UNCAPTURED


def test_collection_factory_defaults():
    @dataclass
    class Config:
        items: list[int] = field(default_factory=list)
        mapping: dict[str, int] = field(default_factory=dict)

    tree = resolve(Config, {})

    assert captured(tree) == {("items",): [], ("mapping",): {}}
    assert tree[("items",)].default == Captured([])


def test_opaque_factory_is_uncaptured():
    @dataclass
    class Inner:
        x: int = 1

    @dataclass
    class Config:
        inner: Inner = field(default_factory=lambda: Inner(x=9))
        other: int = 2

    tree = resolve(Config, {})

    assert captured(tree) == {("other",): 2}
    assert tree[("inner",)].default is UNCAPTURED


def test_initvar_default_is_included():
    @dataclass
    class Config:
        scale: InitVar[float] = 2.0
        value: float = 1.0

    assert captured(resolve(Config, {})) == {("scale",): 2.0, ("value",): 1.0}


def test_annotated_metadata_does_not_change_resolution():
    @dataclass
    class Config:
        a: Annotated[int, "meta"] = 1

    assert captured(resolve(Config, {})) == {("a",): 1}


def test_resolved_config_reconstructs_directly():
    @dataclass
    class Config:
        a: int = 1
        b: str = "test"

    values = {path[0]: value for path, value in captured(resolve(Config, {})).items()}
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

    file_origin = Origin(kind="file", source=Path("config.json"))
    tree = ProvenanceNode.mapping()
    tree.assign_source(("inner", "b"), 2, file_origin)

    recorded = resolve(Config, {}, tree=tree)

    assert recorded[("inner", "b")].origins == (file_origin,)
    assert recorded[("inner",)].default is UNCAPTURED


def test_default_does_not_create_false_overlap():
    @dataclass
    class Config:
        output_dir: str = field(default_factory=lambda: ".")

    generated = Origin(kind="generated")
    tree = ProvenanceNode.mapping()
    tree.assign_source(("output_dir",), "results", generated)

    recorded = resolve(Config, {}, tree=tree)

    assert recorded[("output_dir",)].origins == (generated,)
    assert recorded[("output_dir",)].default is None
    recorded.check_overlaps(error=True)


def test_empty_collection_default_coexists_with_source_child():
    @dataclass
    class Config:
        items: list[int] = field(default_factory=list)

    tree = ProvenanceNode.mapping()
    tree.assign_source(("items", "extra"), 1, Origin(kind="cli"))

    recorded = resolve(Config, {}, tree=tree)

    assert captured(recorded) == {("items",): []}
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
