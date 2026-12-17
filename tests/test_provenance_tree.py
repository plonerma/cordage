"""Unit tests for the ProvenanceNode tree model."""

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from cordage.utils.provenance import (
    UNCAPTURED,
    Captured,
    Origin,
    ProvenanceNode,
    Uncaptured,
)


def test_mapping_node_has_only_mapping_children():
    node = ProvenanceNode.mapping()
    assert node.kind == "mapping"
    assert node.origins == ()
    assert node.children == {}
    assert node.elements == []
    assert node.default is None


def test_sequence_node_has_only_positional_children():
    node = ProvenanceNode.sequence()
    assert node.kind == "sequence"
    assert node.children == {}
    assert node.elements == []


def test_value_node_has_no_children():
    node = ProvenanceNode.value()
    assert node.kind == "value"
    assert node.children == {}
    assert node.elements == []


def test_constructors_keep_supplied_payloads():
    child = ProvenanceNode.value()
    file_origin = Origin(kind="file", source=Path("a.json"))
    mapping = ProvenanceNode.mapping(
        origins=(file_origin,), children={"a": child}, default=Captured(1)
    )
    sequence = ProvenanceNode.sequence(origins=(Origin(kind="cli"),), elements=[child, None])
    value = ProvenanceNode.value(default=UNCAPTURED)

    assert mapping.origins == (file_origin,)
    assert mapping.children == {"a": child}
    assert mapping.elements == []
    assert mapping.default == Captured(1)
    assert sequence.origins == (Origin(kind="cli"),)
    assert sequence.elements == [child, None]
    assert sequence.children == {}
    assert value.default is UNCAPTURED


def test_winner_is_last_origin():
    first = Origin(kind="file", source=Path("a.json"))
    second = Origin(kind="cli")
    node = ProvenanceNode.value(origins=(first, second))
    assert node.winner == second


def test_no_origins_means_no_winner_and_no_overlap():
    node = ProvenanceNode.value()
    assert node.winner is None
    assert not node.is_overlap


def test_single_origin_is_not_overlap():
    node = ProvenanceNode.value(origins=(Origin(kind="file", source=Path("a.json")),))
    assert node.is_overlap is False


def test_multiple_own_origins_are_overlap():
    node = ProvenanceNode.value(
        origins=(Origin(kind="file", source=Path("a.json")), Origin(kind="cli"))
    )
    assert node.is_overlap


@pytest.mark.parametrize(
    ("origins", "expected"),
    [
        ((Origin(kind="file", source=Path("a.json")), Origin(kind="series")), "file"),
        ((Origin(kind="cli"), Origin(kind="api"), Origin(kind="series")), "api"),
        ((Origin(kind="series"),), None),
        ((Origin(kind="cli"),), None),
        ((), None),
    ],
)
def test_source_overwritten_by_series(origins, expected):
    node = ProvenanceNode.value(origins=origins)
    result = node.source_overwritten_by_series()
    assert (result.kind if result else None) == expected


def test_captured_payload_is_frozen_and_compares_by_value():
    captured = Captured({"a": 1})
    assert captured == Captured({"a": 1})
    attribute = "value"
    with pytest.raises(FrozenInstanceError):
        setattr(captured, attribute, 2)


def test_uncaptured_is_one_value():
    assert UNCAPTURED == Uncaptured()
    assert isinstance(UNCAPTURED, Uncaptured)
    assert UNCAPTURED is not None


def test_nodes_compare_structurally():
    assert ProvenanceNode.value(origins=(Origin(kind="cli"),)) == ProvenanceNode.value(
        origins=(Origin(kind="cli"),)
    )
    assert ProvenanceNode.value() != ProvenanceNode.value(default=UNCAPTURED)


def test_legacy_default_unknown_origin_still_constructs():
    assert Origin(kind="default-unknown").kind == "default-unknown"
