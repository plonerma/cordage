"""Tests for the spec-based resolution walk and its provenance."""

from dataclasses import InitVar, dataclass, field
from pathlib import Path
from typing import Annotated

from cordage.config_resolution import resolve_defaults_with_provenance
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

    resolved, recorded = resolve_defaults_with_provenance(Config, {"a": 5}, origins=origins)

    assert resolved == {"a": 5, "b": "test"}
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

    resolved, origins = resolve_defaults_with_provenance(Outer)

    assert resolved == {"inner": {"x": 1, "label": "inner"}}
    assert origins[("inner", "x")].winner == Origin(kind="default")
    assert origins[("inner", "label")].winner == Origin(kind="default")


def test_collection_factory_defaults():
    @dataclass
    class Config:
        items: list[int] = field(default_factory=list)
        mapping: dict[str, int] = field(default_factory=dict)

    resolved, origins = resolve_defaults_with_provenance(Config)

    assert resolved == {"items": [], "mapping": {}}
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

    resolved, origins = resolve_defaults_with_provenance(Config)

    assert resolved == {"other": 2}
    assert origins[("inner",)].winner == Origin(kind="default-unknown")


def test_initvar_default_is_included():
    @dataclass
    class Config:
        scale: InitVar[float] = 2.0
        value: float = 1.0

    resolved, origins = resolve_defaults_with_provenance(Config)

    assert resolved == {"scale": 2.0, "value": 1.0}
    assert origins[("scale",)].winner.kind == "default"


def test_annotated_metadata_does_not_change_resolution():
    @dataclass
    class Config:
        a: Annotated[int, "meta"] = 1

    resolved, origins = resolve_defaults_with_provenance(Config)

    assert resolved == {"a": 1}
    assert origins[("a",)].winner.kind == "default"


def test_resolved_config_reconstructs_directly():
    @dataclass
    class Config:
        a: int = 1
        b: str = "test"

    resolved, _ = resolve_defaults_with_provenance(Config)

    assert from_dict(Config, resolved) == Config()
