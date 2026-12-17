"""Unit tests for the ProvenanceNode tree model."""

from dataclasses import FrozenInstanceError, dataclass
from pathlib import Path
from typing import Any

import pytest

from cordage.exceptions import ConfigConflictError, DecodingError, InvalidValueError
from cordage.utils.field_path import ConfigFieldPath
from cordage.utils.provenance import (
    UNCAPTURED,
    Captured,
    Origin,
    ProvenanceNode,
    Uncaptured,
)


def paths_with_origins(tree: ProvenanceNode) -> set[tuple[Any, ...]]:
    """Config paths whose nodes in the tree have recorded origins."""
    return {tuple(path) for path, node in tree.walk() if path and node.origins}


def test_mapping_node_has_only_mapping_children():
    node = ProvenanceNode.mapping()
    assert node.kind == "mapping"
    assert node.origins == ()
    assert node.children == {}
    assert node.default is None


def test_sequence_node_has_only_positional_children():
    node = ProvenanceNode.sequence()
    assert node.kind == "sequence"
    assert node.children == {}


def test_value_node_has_no_children():
    node = ProvenanceNode.value()
    assert node.kind == "value"
    assert node.children == {}


def test_constructors_keep_supplied_payloads():
    child = ProvenanceNode.value()
    file_origin = Origin.file("a.json")
    mapping = ProvenanceNode.mapping(
        origins=(file_origin,), children={"a": child}, default=Captured(1)
    )
    sequence = ProvenanceNode.sequence(
        origins=(Origin(kind="cli"),), children={0: child, 2: child}
    )
    value = ProvenanceNode.value(default=UNCAPTURED)

    assert mapping.origins == (file_origin,)
    assert mapping.children == {"a": child}
    assert mapping.default == Captured(1)
    assert sequence.origins == (Origin(kind="cli"),)
    assert sequence.children == {0: child, 2: child}
    assert value.default is UNCAPTURED


def test_constructors_copy_supplied_child_map():
    children = {"a": ProvenanceNode.value()}
    node = ProvenanceNode.mapping(children=children)
    children["b"] = ProvenanceNode.value()
    assert set(node.children) == {"a"}


def test_last_origin_is_last_supplied():
    first = Origin.file("a.json")
    second = Origin(kind="cli")
    node = ProvenanceNode.value(origins=(first, second))
    assert node.last_origin == second


def test_no_origins_means_no_last_origin_and_no_overlap():
    node = ProvenanceNode.value()
    assert node.last_origin is None
    assert not node.has_multiple_origins


def test_single_origin_is_not_overlap():
    node = ProvenanceNode.value(origins=(Origin.file("a.json"),))
    assert node.has_multiple_origins is False


def test_multiple_own_origins_are_overlap():
    node = ProvenanceNode.value(origins=(Origin.file("a.json"), Origin(kind="cli")))
    assert node.has_multiple_origins


@dataclass
class DeclaringConfig:
    a: int = 1


def test_file_origin_round_trips_with_details():
    origin = Origin.file(Path("a.json"), sha256="abc")

    assert origin.to_dict() == {
        "kind": "file",
        "details": {"source": "a.json", "sha256": "abc"},
    }
    assert Origin.from_dict(origin.to_dict()) == origin
    assert str(origin) == "file:a.json"


def test_with_sha256_returns_a_new_origin():
    origin = Origin.file("a.json")

    assert origin.with_sha256("abc") == Origin.file("a.json", sha256="abc")
    assert origin.details["sha256"] is None


def test_default_origin_names_the_declaring_class_field_and_mechanism():
    origin = Origin.default(DeclaringConfig, "a", "factory")

    assert origin.details == {
        "class": f"{DeclaringConfig.__module__}.{DeclaringConfig.__qualname__}",
        "field": "a",
        "mechanism": "factory",
    }
    assert str(origin) == (
        f"default:{DeclaringConfig.__module__}.{DeclaringConfig.__qualname__}.a (factory)"
    )
    assert Origin.from_dict(origin.to_dict()) == origin


@pytest.mark.parametrize(
    "data",
    [
        {"kind": "file", "details": {}},
        {"kind": "file", "details": {"source": 1}},
        {"kind": "file", "details": {"source": "a.json", "extra": 1}},
        {"kind": "default", "details": {"class": "X"}},
        {"kind": "default", "details": {"class": "X", "field": "a", "mechanism": "bogus"}},
        {"kind": "cli", "details": {"source": "a.json"}},
        {"kind": "cli"},
    ],
)
def test_from_dict_rejects_malformed_origins(data):
    with pytest.raises(DecodingError):
        Origin.from_dict(data)


@pytest.mark.parametrize(
    ("origins", "expected"),
    [
        ((Origin.file("a.json"), Origin(kind="series")), "file"),
        ((Origin(kind="cli"), Origin(kind="api"), Origin(kind="series")), "api"),
        ((Origin(kind="series"),), None),
        ((Origin(kind="cli"),), None),
        ((), None),
    ],
)
def test_overwritten_source(origins, expected):
    node = ProvenanceNode.value(origins=origins)
    result = node.overwritten_source()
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


def test_node_at_navigates_mapping_and_sequence_nodes():
    leaf = ProvenanceNode.value(origins=(Origin(kind="cli"),))
    tree = ProvenanceNode.mapping(
        children={
            "items": ProvenanceNode.sequence(children={0: leaf}),
            "inner": ProvenanceNode.mapping(children={"x": leaf}),
        }
    )
    assert tree.node_at(("inner", "x")) is leaf
    assert tree[("items", 0)] is leaf
    assert tree[()] is tree


def test_node_at_returns_none_for_absent_or_invalid_paths():
    tree = ProvenanceNode.mapping(
        children={"items": ProvenanceNode.sequence(children={0: ProvenanceNode.value()})}
    )
    assert tree.node_at(("missing",)) is None
    assert tree.node_at(("items", 1)) is None
    assert tree.node_at(("items", -1)) is None
    assert tree.node_at(("items", "x")) is None
    assert tree.node_at(("missing", "deeper")) is None


def test_getitem_raises_key_error_when_absent():
    tree = ProvenanceNode.mapping()
    with pytest.raises(KeyError, match="missing"):
        tree[("missing",)]


def test_present_none_value_blocks_navigation():
    scalar = ProvenanceNode.value(origins=(Origin(kind="cli"),))
    tree = ProvenanceNode.mapping(children={"a": scalar})
    assert tree.node_at(("a",)) is scalar
    assert tree.node_at(("a", "b")) is None


def test_walk_traversal_is_deterministic_and_skips_absent_positions():
    first = ProvenanceNode.value()
    second = ProvenanceNode.value()
    tree = ProvenanceNode.mapping(
        children={
            "b": ProvenanceNode.value(),
            "items": ProvenanceNode.sequence(children={0: first, 2: second}),
            "a": ProvenanceNode.mapping(children={"x": ProvenanceNode.value()}),
        }
    )
    paths = [path for path, _ in tree.walk()]
    assert paths == [
        ConfigFieldPath(()),
        ConfigFieldPath(("a",)),
        ConfigFieldPath(("a", "x")),
        ConfigFieldPath(("b",)),
        ConfigFieldPath(("items",)),
        ConfigFieldPath(("items", 0)),
        ConfigFieldPath(("items", 2)),
    ]
    assert all(node is not None for _, node in tree.walk())


def test_copy_is_structurally_equal_but_independent():
    tree = ProvenanceNode.mapping(
        origins=(Origin(kind="cli"),),
        children={"a": ProvenanceNode.mapping(children={"b": ProvenanceNode.value()})},
    )
    duplicate = tree.copy()
    assert duplicate == tree
    duplicate.children["a"].children["b"].origins = (Origin(kind="api"),)
    assert tree.children["a"].children["b"].origins == ()


def test_record_source_records_origin_at_leaf():
    origin = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.record_source(("inner", "x"), 1, origin)
    assert tree[("inner", "x")].kind == "value"
    assert tree[("inner", "x")].origins == (origin,)
    assert tree[("inner",)].origins == ()


def test_record_source_non_empty_mapping_merges_leaves():
    origin = Origin.file("a.json")
    tree = ProvenanceNode.mapping()
    tree.record_source(("inner",), {"x": 1, "nested": {"y": 2}}, origin)
    assert tree[("inner",)].kind == "mapping"
    assert tree[("inner",)].origins == ()
    assert tree[("inner", "x")].origins == (origin,)
    assert tree[("inner", "nested", "y")].origins == (origin,)


def test_empty_mapping_keeps_origin_after_later_children():
    first = Origin.file("a.json")
    second = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.record_source(("m",), 1, first)
    tree.record_source(("m",), {}, second)
    assert tree[("m",)].origins == (first, second)
    assert tree[("m",)].has_multiple_origins
    tree.record_source(("m", "a"), 2, second)
    assert tree[("m",)].origins == (first, second)
    assert tree[("m", "a")].origins == (second,)


def test_whole_sequence_assignment_origin_on_container_only():
    origin = Origin.file("a.json")
    tree = ProvenanceNode.mapping()
    tree.record_source(("items",), [{"x": 1}, 2], origin)
    container = tree[("items",)]
    assert container.kind == "sequence"
    assert container.origins == (origin,)
    assert tree[("items", 0)].origins == ()
    assert tree[("items", 0, "x")].origins == ()
    assert tree[("items", 1)].origins == ()


def test_tuple_assignment_builds_sequence():
    tree = ProvenanceNode.mapping()
    tree.record_source(("pair",), (1, 2), Origin(kind="cli"))
    assert tree[("pair",)].kind == "sequence"
    assert set(tree[("pair",)].children) == {0, 1}


def test_whole_assignment_prunes_subtree_and_default():
    first = Origin.file("a.json")
    second = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.record_source(("m",), [1, 2], first)
    tree[("m",)].default = Captured("old")
    tree.record_source(("m",), 5, second)
    node = tree[("m",)]
    assert node.kind == "value"
    assert node.origins == (first, second)
    assert node.children == {}
    assert node.default is None


def test_container_replacement_prunes_element_override():
    file = Origin.file("a.json")
    cli = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.record_source_batch([(("items",), [1, 2])], file)
    tree.record_source_batch([(("items", 0), 9)], cli)
    assert tree[("items", 0)].origins == (cli,)
    tree.record_source_batch([(("items",), [3, 4])], cli)
    assert tree[("items",)].origins == (file, cli)
    assert tree[("items", 0)].origins == ()


def test_cross_source_element_override_keeps_container_origin():
    file = Origin.file("a.json")
    cli = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.record_source_batch([(("items",), [1, 2])], file)
    tree.record_source_batch([(("items", 0), 9)], cli)
    assert tree[("items",)].origins == (file,)
    assert tree[("items", 0)].origins == (cli,)


@pytest.mark.parametrize(
    "path",
    [("missing", 0), ("items", 2), ("items", -1)],
)
def test_invalid_indexed_targets_raise(path):
    tree = ProvenanceNode.mapping()
    tree.record_source_batch([(("items",), [1, 2])], Origin(kind="cli"))
    with pytest.raises(ConfigConflictError):
        tree.record_source(path, 5, Origin(kind="api"))


def test_scalar_and_set_targets_reject_indexing():
    tree = ProvenanceNode.mapping()
    tree.record_source(("a",), 1, Origin(kind="cli"))
    tree.record_source(("b",), {1, 2}, Origin(kind="cli"))
    for path in (("a", 0), ("b", 0)):
        with pytest.raises(ConfigConflictError):
            tree.record_source(path, 5, Origin(kind="api"))


def test_record_source_batch_ignores_filtered_paths_before_conflict_check():
    tree = ProvenanceNode.mapping()
    tree.record_source_batch(
        [(("skip",), 1), (("skip", "x"), 2)], Origin(kind="cli"), ignore=["skip"]
    )
    assert tree.children == {}


def test_record_source_batch_rejects_mixed_container_and_element_paths():
    tree = ProvenanceNode.mapping()
    origin = Origin(kind="cli")
    with pytest.raises(ConfigConflictError, match="conflict"):
        tree.record_source_batch([(("items",), [1, 2]), (("items", 0), 9)], origin)
    with pytest.raises(ConfigConflictError):
        tree.record_source_batch([(("a",), 1), (("a",), 2)], origin)


def test_present_none_is_a_value_and_blocks_deeper_paths():
    tree = ProvenanceNode.mapping()
    tree.record_source(("a",), None, Origin(kind="cli"))
    assert tree[("a",)].kind == "value"
    with pytest.raises(ConfigConflictError):
        tree.record_source(("a", "b"), 1, Origin(kind="api"))


def test_non_string_mapping_keys_are_skipped_in_empty_tree():
    tree = ProvenanceNode.mapping()
    tree.record_source(("m",), {1: "a", "b": 2}, Origin(kind="cli"))
    assert set(tree[("m",)].children) == {"b"}


def test_record_default_attaches_captured_value():
    tree = ProvenanceNode.mapping()
    assert tree.record_default(("inner", "x"), 3) is True
    assert tree[("inner", "x")].default == Captured(3)
    assert tree[("inner", "x")].origins == ()


def test_record_default_attaches_uncaptured_marker():
    tree = ProvenanceNode.mapping()
    assert tree.record_default(("opaque",), UNCAPTURED) is True
    assert tree[("opaque",)].default is UNCAPTURED


def test_record_default_attaches_its_origin():
    tree = ProvenanceNode.mapping()
    origin = Origin.default(DeclaringConfig, "a", "literal")

    assert tree.record_default(("a",), 1, origin=origin) is True
    assert tree[("a",)].origins == (origin,)
    assert tree[("a",)].default == Captured(1)


def test_repeated_default_resolution_keeps_one_origin():
    tree = ProvenanceNode.mapping()
    origin = Origin.default(DeclaringConfig, "a", "literal")

    assert tree.record_default(("a",), 1, origin=origin) is True
    assert tree.record_default(("a",), 2, origin=origin) is False
    assert tree[("a",)].origins == (origin,)
    assert tree[("a",)].default == Captured(1)


def test_record_default_is_blocked_by_source_origin():
    origin = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.record_source(("a",), 1, origin)
    assert tree.record_default(("a",), 2) is False
    assert tree[("a",)].origins == (origin,)
    assert tree[("a",)].default is None


def test_default_under_supplied_container_keeps_ancestor_origin():
    origin = Origin.file("a.json")
    tree = ProvenanceNode.mapping()
    tree.record_source(("items",), [{"x": 1}], origin)
    assert tree.record_default(("items", 0, "label"), "inner") is True
    assert tree[("items",)].origins == (origin,)
    assert tree[("items", 0)].default is None
    assert tree[("items", 0, "label")].default == Captured("inner")
    assert tree[("items", 0, "x")].origins == ()


def test_record_default_never_prunes_source_children():
    origin = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.record_source(("m",), {"a": 1}, origin)
    assert tree.record_default(("m", "b"), 2) is True
    assert tree[("m",)].origins == ()
    assert tree[("m", "a")].origins == (origin,)
    assert tree[("m", "b")].default == Captured(2)


def test_first_default_wins():
    tree = ProvenanceNode.mapping()
    assert tree.record_default(("a",), 1) is True
    assert tree.record_default(("a",), 2) is False
    assert tree[("a",)].default == Captured(1)


def test_record_default_skips_missing_sequence_targets():
    tree = ProvenanceNode.mapping()
    assert tree.record_default(("items", 0, "label"), "x") is False
    tree.record_source(("items",), [{"x": 1}], Origin(kind="cli"))
    assert tree.record_default(("items", 0, "label"), "x") is True
    assert tree.record_default(("items", 1, "label"), "x") is False


def test_record_default_is_blocked_by_present_scalar():
    tree = ProvenanceNode.mapping()
    tree.record_source(("a",), 1, Origin(kind="cli"))
    assert tree.record_default(("a", "b"), 2) is False


def test_record_source_rejects_default_origins():
    tree = ProvenanceNode.mapping()
    origin = Origin(kind="default", details={"class": "X", "field": "a", "mechanism": "literal"})
    with pytest.raises(InvalidValueError, match="record_default"):
        tree.record_source(("a",), 1, origin)
    with pytest.raises(InvalidValueError, match="record_default"):
        tree.record_source_batch([(("a",), 1)], origin)


def test_record_default_rejects_root_path():
    tree = ProvenanceNode.mapping()
    with pytest.raises(InvalidValueError, match="root"):
        tree.record_default((), 1)


def test_tree_round_trip_with_all_node_kinds():
    tree = ProvenanceNode.mapping(origins=(Origin.file("a.json"),))
    tree.record_source(("items",), [{"x": 1}], Origin(kind="cli"))
    tree.record_source(("empty",), {}, Origin(kind="api"))
    tree.record_default(("items", 0, "label"), "inner")
    tree.record_default(("opaque",), UNCAPTURED)

    data = tree.to_dict()
    loaded = ProvenanceNode.from_dict(data)

    assert loaded == tree
    assert data["kind"] == "mapping"
    assert data["origins"][0]["details"]["source"] == "a.json"
    assert data["children"]["empty"]["origins"][0] == {"kind": "api", "details": {}}
    assert data["children"]["items"]["children"]["0"]["children"]["label"]["default"] == {
        "captured": "inner"
    }
    assert data["children"]["opaque"]["default"] == {"uncaptured": True}


def test_tree_round_trip_uses_sparse_sequence_children():
    tree = ProvenanceNode.mapping()
    tree.record_source(("items",), [1, 2, 3], Origin(kind="cli"))
    del tree[("items",)].children[1]

    data = tree.to_dict()
    assert sorted(data["children"]["items"]["children"]) == ["0", "2"]
    loaded = ProvenanceNode.from_dict(data)
    assert loaded == tree


def test_empty_sequence_round_trips():
    tree = ProvenanceNode.sequence()
    assert ProvenanceNode.from_dict(tree.to_dict()) == tree


@pytest.mark.parametrize(
    "data",
    [
        {"kind": "unknown", "origins": []},
        {"kind": "mapping", "origins": {}, "children": {}},
        {"kind": "sequence", "origins": [], "children": []},
        {"kind": "sequence", "origins": [], "children": {"01": {"kind": "value"}}},
        {"kind": "sequence", "origins": [], "children": {"0": None}},
        {"kind": "value", "origins": [], "children": {"a": {"kind": "value"}}},
        {"kind": "value", "origins": [], "default": {"bad": True}},
        {"kind": "value", "origins": [{"kind": "bogus"}]},
    ],
)
def test_from_dict_rejects_malformed_nodes(data):
    with pytest.raises(DecodingError):
        ProvenanceNode.from_dict(data)


def test_record_source_with_ignore():
    tree = ProvenanceNode.mapping()
    first = Origin.file("a.json")
    second = Origin(kind="cli")

    tree.record_source(("alpha",), 1, first)
    tree.record_source(("alpha",), 2, second)
    tree.record_source(("beta",), 3, second)
    tree.record_source(("gamma",), 4, second, ignore=["gamma"])

    assert tree[("alpha",)].origins == (first, second)
    assert tree[("beta",)].origins == (second,)
    assert ("gamma",) not in paths_with_origins(tree)


def test_replaced_subtree_is_pruned():
    tree = ProvenanceNode.mapping()
    file_origin = Origin.file("a.json")
    tree.record_source(("training",), {"lr": 1, "batch_size": 32}, file_origin)

    tree.record_source(("training",), "scalar", Origin(kind="cli"))

    assert paths_with_origins(tree) == {("training",)}
    assert tree[("training",)].origins == (Origin(kind="cli"),)

    tree.record_source(("training",), {"lr": 1}, file_origin)

    assert paths_with_origins(tree) == {("training",), ("training", "lr")}
    assert tree[("training", "lr")].origins == (file_origin,)


def test_overlaps_summary_limits_examples():
    tree = ProvenanceNode.mapping()

    assert tree.overlaps_summary() == ""

    for i in range(12):
        name = f"field{i}"
        tree.record_source((name,), 1, Origin.file(f"{i}.json"))
        tree.record_source((name,), 2, Origin(kind="cli"))

    summary = tree.overlaps_summary(limit=3)

    assert "'field0'" in summary
    assert "'field10'" in summary  # walk() sorts keys lexicographically
    assert "'field2'" not in summary
    assert "and 9 more" in summary
