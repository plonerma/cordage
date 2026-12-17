"""Tests for the spec-based resolution walk and its provenance."""

from dataclasses import InitVar, dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, Optional, Union, cast

import cordage
from cordage.config_resolution import resolve_defaults_with_provenance
from cordage.utils.field_path import ConfigFieldPath
from cordage.utils.log import logger
from cordage.utils.provenance import Origin, ProvenanceMap
from cordage.utils.serialization import from_dict


def test_default_origin_is_recorded_only_for_absent_fields():
    """Only fields filled from defaults get a default origin."""

    @dataclass
    class Config:
        a: int = 1
        b: str = "test"

    file_origin = Origin(kind="file", source=Path("config.json"))
    origins = ProvenanceMap()
    origins.add(("a",), file_origin)

    defaults, recorded = resolve_defaults_with_provenance(Config, {"a": 5}, origins=origins)

    assert defaults == {ConfigFieldPath(("b",)): "test"}
    assert recorded[("a",)].origins == (file_origin,)
    assert recorded[("b",)].winner == Origin(kind="default")


def test_dataclass_factory_is_walked_without_instantiation():
    @dataclass
    class Inner:
        x: int = 1
        label: str = "inner"

    @dataclass
    class Outer:
        inner: Inner = field(default_factory=Inner)

    defaults, origins = resolve_defaults_with_provenance(Outer, {})

    assert defaults == {
        ConfigFieldPath(("inner", "x")): 1,
        ConfigFieldPath(("inner", "label")): "inner",
    }
    assert origins[("inner", "x")].winner == Origin(kind="default")
    assert origins[("inner", "label")].winner == Origin(kind="default")


def test_plain_dataclass_default_is_unknown():
    """A field default is applied by dacite; it is not replayable."""

    @dataclass(frozen=True)
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        inner: Inner = Inner(a=2)
        other: int = 3

    defaults, origins = resolve_defaults_with_provenance(Config, {})

    assert defaults == {ConfigFieldPath(("other",)): 3}
    assert origins[("inner",)].winner == Origin(kind="default-unknown")


def test_plain_mapping_default_for_dataclass_is_unknown():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        inner: Inner = field(default=cast(Any, MappingProxyType({"a": 2})))

    defaults, origins = resolve_defaults_with_provenance(Config, {})

    assert defaults == {}
    assert origins[("inner",)].winner == Origin(kind="default-unknown")


def test_optional_and_union_dataclass_factories_are_walked():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        maybe: Inner | None = field(default_factory=Inner)
        either: Inner | str = field(default_factory=Inner)

    defaults, origins = resolve_defaults_with_provenance(Config, {})

    assert defaults == {
        ConfigFieldPath(("maybe", "a")): 1,
        ConfigFieldPath(("either", "a")): 1,
    }
    assert origins[("maybe", "a")].winner == Origin(kind="default")
    assert origins[("either", "a")].winner == Origin(kind="default")


def test_typing_union_dataclass_factory_is_walked():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Config:
        maybe: Optional[Inner] = field(default_factory=Inner)  # noqa: UP045
        either: Union[Inner, str] = field(default_factory=Inner)  # noqa: UP007

    defaults, _ = resolve_defaults_with_provenance(Config, {})

    assert defaults == {
        ConfigFieldPath(("maybe", "a")): 1,
        ConfigFieldPath(("either", "a")): 1,
    }


def test_unaccepted_dataclass_factory_is_unknown():
    @dataclass
    class Inner:
        a: int = 1

    @dataclass
    class Other:
        b: int = 2

    @dataclass
    class Config:
        inner: Inner = field(default_factory=cast(Any, Other))

    defaults, origins = resolve_defaults_with_provenance(Config, {})

    assert defaults == {}
    assert origins[("inner",)].winner == Origin(kind="default-unknown")


def test_given_partial_mapping_records_missing_defaults():
    @dataclass
    class Inner:
        a: int = 1
        b: str = "inner"

    @dataclass
    class Config:
        inner: Inner = field(default_factory=Inner)

    defaults, origins = resolve_defaults_with_provenance(Config, {"inner": {"b": "given"}})

    assert defaults == {ConfigFieldPath(("inner", "a")): 1}
    assert origins[("inner", "a")].winner == Origin(kind="default")


def test_given_mapping_finds_dataclass_after_scalar_branch():
    """Find a dataclass branch even if a scalar comes first."""

    @dataclass
    class Inner:
        a: int = 1
        b: str = "inner"

    @dataclass
    class Config:
        modern: str | Inner = field(default_factory=Inner)
        legacy: Union[str, Inner] = field(default_factory=Inner)  # noqa: UP007

    given = {"modern": {"b": "x"}, "legacy": {"b": "y"}}
    defaults, _ = resolve_defaults_with_provenance(Config, given)

    assert defaults == {
        ConfigFieldPath(("modern", "a")): 1,
        ConfigFieldPath(("legacy", "a")): 1,
    }


def test_collection_factory_defaults():
    @dataclass
    class Config:
        items: list[int] = field(default_factory=list)
        mapping: dict[str, int] = field(default_factory=dict)

    defaults, origins = resolve_defaults_with_provenance(Config, {})

    assert defaults == {
        ConfigFieldPath(("items",)): [],
        ConfigFieldPath(("mapping",)): {},
    }
    assert origins[("items",)].winner.kind == "default"
    assert origins[("mapping",)].winner.kind == "default"


def test_opaque_factory_is_omitted_and_flagged():
    @dataclass
    class Inner:
        x: int = 1

    @dataclass
    class Config:
        inner: Inner = field(default_factory=lambda: Inner(x=9))
        other: int = 2

    defaults, origins = resolve_defaults_with_provenance(Config, {})

    assert defaults == {ConfigFieldPath(("other",)): 2}
    assert origins[("inner",)].winner == Origin(kind="default-unknown")


def test_initvar_default_is_included():
    @dataclass
    class Config:
        scale: InitVar[float] = 2.0
        value: float = 1.0

    defaults, origins = resolve_defaults_with_provenance(Config, {})

    assert defaults == {
        ConfigFieldPath(("scale",)): 2.0,
        ConfigFieldPath(("value",)): 1.0,
    }
    assert origins[("scale",)].winner.kind == "default"


def test_annotated_metadata_does_not_change_resolution():
    @dataclass
    class Config:
        a: Annotated[int, "meta"] = 1

    defaults, origins = resolve_defaults_with_provenance(Config, {})

    assert defaults == {ConfigFieldPath(("a",)): 1}
    assert origins[("a",)].winner.kind == "default"


def test_resolved_config_reconstructs_directly():
    @dataclass
    class Config:
        a: int = 1
        b: str = "test"

    defaults, _ = resolve_defaults_with_provenance(Config, {})

    resolved = {path[0]: value for path, value in defaults.items()}
    assert from_dict(Config, resolved) == Config()


def test_default_origin_does_not_prune_existing_subtree():
    @dataclass
    class Inner:
        a: int = 1

    def make_inner() -> Inner:
        return Inner()

    @dataclass
    class Config:
        inner: Inner = field(default_factory=make_inner)

    file_origin = Origin(kind="file", source=Path("config.json"))
    origins = ProvenanceMap()
    origins.add(("inner", "b"), file_origin)

    defaults, recorded = resolve_defaults_with_provenance(Config, {}, origins=origins)

    assert defaults == {}
    assert recorded[("inner", "b")].origins == (file_origin,)
    assert ("inner",) not in recorded


def test_default_origin_does_not_create_false_overlap():
    @dataclass
    class Config:
        output_dir: str = field(default_factory=lambda: ".")

    generated = Origin(kind="generated")
    origins = ProvenanceMap()
    origins.add(("output_dir",), generated)

    defaults, recorded = resolve_defaults_with_provenance(Config, {}, origins=origins)

    assert defaults == {}
    assert recorded[("output_dir",)].origins == (generated,)
    recorded.check_overlaps(error=True)


def test_empty_collection_default_skipped_on_overlap():
    @dataclass
    class Config:
        items: list[int] = field(default_factory=list)

    origins = ProvenanceMap()
    origins.add(("items", "extra"), Origin(kind="cli"))

    defaults, recorded = resolve_defaults_with_provenance(Config, {}, origins=origins)

    assert defaults == {}
    assert ("items",) not in recorded
    assert recorded[("items", "extra")].winner.kind == "cli"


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


def test_default_unknown_warns_only_with_defaults(settings, monkeypatch):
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
