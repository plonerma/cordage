"""Tests for the spec-based resolution walk and its provenance."""

from dataclasses import dataclass
from pathlib import Path

from cordage.config_resolution import resolve_config
from cordage.utils.provenance import Origin, ProvenanceMap


def test_default_origin_is_recorded_only_for_absent_fields():
    """Only fields filled from defaults get a default origin."""

    @dataclass
    class Config:
        a: int = 1
        b: str = "test"

    file_origin = Origin(kind="file", source=Path("config.json"))
    origins = ProvenanceMap()
    origins.add(("a",), file_origin)

    resolved, recorded = resolve_config(Config, {"a": 5}, origins=origins)

    assert resolved == {"a": 5, "b": "test"}
    assert recorded[("a",)].origins == (file_origin,)
    assert recorded[("b",)].winner == Origin(kind="default")
