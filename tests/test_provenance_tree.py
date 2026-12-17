"""Unit tests for the ProvenanceNode tree model."""

from dataclasses import FrozenInstanceError
from pathlib import Path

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
    file_origin = Origin(kind="file", source=Path("a.json"))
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


def test_get_navigates_mapping_and_sequence_nodes():
    leaf = ProvenanceNode.value(origins=(Origin(kind="cli"),))
    tree = ProvenanceNode.mapping(
        children={
            "items": ProvenanceNode.sequence(children={0: leaf}),
            "inner": ProvenanceNode.mapping(children={"x": leaf}),
        }
    )
    assert tree.get(("inner", "x")) is leaf
    assert tree[("items", 0)] is leaf
    assert tree[()] is tree


def test_get_returns_none_for_absent_or_invalid_paths():
    tree = ProvenanceNode.mapping(
        children={"items": ProvenanceNode.sequence(children={0: ProvenanceNode.value()})}
    )
    assert tree.get(("missing",)) is None
    assert tree.get(("items", 1)) is None
    assert tree.get(("items", -1)) is None
    assert tree.get(("items", "x")) is None
    assert tree.get(("missing", "deeper")) is None


def test_getitem_raises_key_error_when_absent():
    tree = ProvenanceNode.mapping()
    with pytest.raises(KeyError, match="missing"):
        tree[("missing",)]


def test_present_none_value_blocks_navigation():
    scalar = ProvenanceNode.value(origins=(Origin(kind="cli"),))
    tree = ProvenanceNode.mapping(children={"a": scalar})
    assert tree.get(("a",)) is scalar
    assert tree.get(("a", "b")) is None


def test_nodes_traversal_is_deterministic_and_skips_absent_positions():
    first = ProvenanceNode.value()
    second = ProvenanceNode.value()
    tree = ProvenanceNode.mapping(
        children={
            "b": ProvenanceNode.value(),
            "items": ProvenanceNode.sequence(children={0: first, 2: second}),
            "a": ProvenanceNode.mapping(children={"x": ProvenanceNode.value()}),
        }
    )
    paths = [path for path, _ in tree.nodes()]
    assert paths == [
        ConfigFieldPath(()),
        ConfigFieldPath(("a",)),
        ConfigFieldPath(("a", "x")),
        ConfigFieldPath(("b",)),
        ConfigFieldPath(("items",)),
        ConfigFieldPath(("items", 0)),
        ConfigFieldPath(("items", 2)),
    ]
    assert all(node is not None for _, node in tree.nodes())


def test_clear_subtree_keeps_own_origins_and_default():
    tree = ProvenanceNode.mapping(
        origins=(Origin(kind="cli"),),
        children={"a": ProvenanceNode.value()},
        default=Captured("x"),
    )
    tree.clear_subtree()
    assert tree.children == {}
    assert tree.origins == (Origin(kind="cli"),)
    assert tree.default == Captured("x")


def test_copy_is_structurally_equal_but_independent():
    tree = ProvenanceNode.mapping(
        origins=(Origin(kind="cli"),),
        children={"a": ProvenanceNode.mapping(children={"b": ProvenanceNode.value()})},
    )
    duplicate = tree.copy()
    assert duplicate == tree
    duplicate.children["a"].children["b"].origins = (Origin(kind="api"),)
    assert tree.children["a"].children["b"].origins == ()


def test_assign_source_records_origin_at_leaf():
    origin = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.assign_source(("inner", "x"), 1, origin)
    assert tree[("inner", "x")].kind == "value"
    assert tree[("inner", "x")].origins == (origin,)
    assert tree[("inner",)].origins == ()


def test_assign_source_non_empty_mapping_merges_leaves():
    origin = Origin(kind="file", source=Path("a.json"))
    tree = ProvenanceNode.mapping()
    tree.assign_source(("inner",), {"x": 1, "nested": {"y": 2}}, origin)
    assert tree[("inner",)].kind == "mapping"
    assert tree[("inner",)].origins == ()
    assert tree[("inner", "x")].origins == (origin,)
    assert tree[("inner", "nested", "y")].origins == (origin,)


def test_empty_mapping_keeps_origin_after_later_children():
    first = Origin(kind="file", source=Path("a.json"))
    second = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.assign_source(("m",), 1, first)
    tree.assign_source(("m",), {}, second)
    assert tree[("m",)].origins == (first, second)
    assert tree[("m",)].is_overlap
    tree.assign_source(("m", "a"), 2, second)
    assert tree[("m",)].origins == (first, second)
    assert tree[("m", "a")].origins == (second,)


def test_whole_sequence_assignment_origin_on_container_only():
    origin = Origin(kind="file", source=Path("a.json"))
    tree = ProvenanceNode.mapping()
    tree.assign_source(("items",), [{"x": 1}, 2], origin)
    container = tree[("items",)]
    assert container.kind == "sequence"
    assert container.origins == (origin,)
    assert tree[("items", 0)].origins == ()
    assert tree[("items", 0, "x")].origins == ()
    assert tree[("items", 1)].origins == ()


def test_tuple_assignment_builds_sequence():
    tree = ProvenanceNode.mapping()
    tree.assign_source(("pair",), (1, 2), Origin(kind="cli"))
    assert tree[("pair",)].kind == "sequence"
    assert set(tree[("pair",)].children) == {0, 1}


def test_whole_assignment_prunes_subtree_and_default():
    first = Origin(kind="file", source=Path("a.json"))
    second = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.assign_source(("m",), [1, 2], first)
    tree[("m",)].default = Captured("old")
    tree.assign_source(("m",), 5, second)
    node = tree[("m",)]
    assert node.kind == "value"
    assert node.origins == (first, second)
    assert node.children == {}
    assert node.default is None


def test_container_replacement_prunes_element_override():
    file = Origin(kind="file", source=Path("a.json"))
    cli = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.apply_source([(("items",), [1, 2])], file)
    tree.apply_source([(("items", 0), 9)], cli)
    assert tree[("items", 0)].origins == (cli,)
    tree.apply_source([(("items",), [3, 4])], cli)
    assert tree[("items",)].origins == (file, cli)
    assert tree[("items", 0)].origins == ()


def test_cross_source_element_override_keeps_container_origin():
    file = Origin(kind="file", source=Path("a.json"))
    cli = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.apply_source([(("items",), [1, 2])], file)
    tree.apply_source([(("items", 0), 9)], cli)
    assert tree[("items",)].origins == (file,)
    assert tree[("items", 0)].origins == (cli,)


@pytest.mark.parametrize(
    "path",
    [("missing", 0), ("items", 2), ("items", -1)],
)
def test_invalid_indexed_targets_raise(path):
    tree = ProvenanceNode.mapping()
    tree.apply_source([(("items",), [1, 2])], Origin(kind="cli"))
    with pytest.raises(ConfigConflictError):
        tree.assign_source(path, 5, Origin(kind="api"))


def test_scalar_and_set_targets_reject_indexing():
    tree = ProvenanceNode.mapping()
    tree.assign_source(("a",), 1, Origin(kind="cli"))
    tree.assign_source(("b",), {1, 2}, Origin(kind="cli"))
    for path in (("a", 0), ("b", 0)):
        with pytest.raises(ConfigConflictError):
            tree.assign_source(path, 5, Origin(kind="api"))


def test_apply_source_ignores_filtered_paths_before_conflict_check():
    tree = ProvenanceNode.mapping()
    tree.apply_source([(("skip",), 1), (("skip", "x"), 2)], Origin(kind="cli"), ignore=["skip"])
    assert tree.children == {}


def test_apply_source_rejects_mixed_container_and_element_paths():
    tree = ProvenanceNode.mapping()
    origin = Origin(kind="cli")
    with pytest.raises(ConfigConflictError, match="conflict"):
        tree.apply_source([(("items",), [1, 2]), (("items", 0), 9)], origin)
    with pytest.raises(ConfigConflictError):
        tree.apply_source([(("a",), 1), (("a",), 2)], origin)


def test_present_none_is_a_value_and_blocks_deeper_paths():
    tree = ProvenanceNode.mapping()
    tree.assign_source(("a",), None, Origin(kind="cli"))
    assert tree[("a",)].kind == "value"
    with pytest.raises(ConfigConflictError):
        tree.assign_source(("a", "b"), 1, Origin(kind="api"))


def test_non_string_mapping_keys_are_skipped_in_empty_tree():
    tree = ProvenanceNode.mapping()
    tree.assign_source(("m",), {1: "a", "b": 2}, Origin(kind="cli"))
    assert set(tree[("m",)].children) == {"b"}


def test_assign_default_attaches_captured_value():
    tree = ProvenanceNode.mapping()
    assert tree.assign_default(("inner", "x"), 3) is True
    assert tree[("inner", "x")].default == Captured(3)
    assert tree[("inner", "x")].origins == ()


def test_assign_default_attaches_uncaptured_marker():
    tree = ProvenanceNode.mapping()
    assert tree.assign_default(("opaque",), UNCAPTURED) is True
    assert tree[("opaque",)].default is UNCAPTURED


def test_assign_default_is_blocked_by_source_origin():
    origin = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.assign_source(("a",), 1, origin)
    assert tree.assign_default(("a",), 2) is False
    assert tree[("a",)].origins == (origin,)
    assert tree[("a",)].default is None


def test_default_under_supplied_container_keeps_ancestor_origin():
    origin = Origin(kind="file", source=Path("a.json"))
    tree = ProvenanceNode.mapping()
    tree.assign_source(("items",), [{"x": 1}], origin)
    assert tree.assign_default(("items", 0, "label"), "inner") is True
    assert tree[("items",)].origins == (origin,)
    assert tree[("items", 0)].default is None
    assert tree[("items", 0, "label")].default == Captured("inner")
    assert tree[("items", 0, "x")].origins == ()


def test_assign_default_never_prunes_source_children():
    origin = Origin(kind="cli")
    tree = ProvenanceNode.mapping()
    tree.assign_source(("m",), {"a": 1}, origin)
    assert tree.assign_default(("m", "b"), 2) is True
    assert tree[("m",)].origins == ()
    assert tree[("m", "a")].origins == (origin,)
    assert tree[("m", "b")].default == Captured(2)


def test_first_default_wins():
    tree = ProvenanceNode.mapping()
    assert tree.assign_default(("a",), 1) is True
    assert tree.assign_default(("a",), 2) is False
    assert tree[("a",)].default == Captured(1)


def test_assign_default_skips_missing_sequence_targets():
    tree = ProvenanceNode.mapping()
    assert tree.assign_default(("items", 0, "label"), "x") is False
    tree.assign_source(("items",), [{"x": 1}], Origin(kind="cli"))
    assert tree.assign_default(("items", 0, "label"), "x") is True
    assert tree.assign_default(("items", 1, "label"), "x") is False


def test_assign_default_is_blocked_by_present_scalar():
    tree = ProvenanceNode.mapping()
    tree.assign_source(("a",), 1, Origin(kind="cli"))
    assert tree.assign_default(("a", "b"), 2) is False


@pytest.mark.parametrize("kind", ["default"])
def test_assign_source_rejects_default_origins(kind):
    tree = ProvenanceNode.mapping()
    origin = Origin(kind=kind)
    with pytest.raises(InvalidValueError, match="assign_default"):
        tree.assign_source(("a",), 1, origin)
    with pytest.raises(InvalidValueError, match="assign_default"):
        tree.apply_source([(("a",), 1)], origin)


def test_assign_default_rejects_root_path():
    tree = ProvenanceNode.mapping()
    with pytest.raises(InvalidValueError, match="root"):
        tree.assign_default((), 1)


def test_tree_round_trip_with_all_node_kinds():
    tree = ProvenanceNode.mapping(origins=(Origin(kind="file", source=Path("a.json")),))
    tree.assign_source(("items",), [{"x": 1}], Origin(kind="cli"))
    tree.assign_source(("empty",), {}, Origin(kind="api"))
    tree.assign_default(("items", 0, "label"), "inner")
    tree.assign_default(("opaque",), UNCAPTURED)

    data = tree.to_dict()
    loaded = ProvenanceNode.from_dict(data)

    assert loaded == tree
    assert data["kind"] == "mapping"
    assert data["children"]["empty"]["origins"][0]["kind"] == "api"
    assert data["children"]["items"]["children"]["0"]["children"]["label"]["default"] == {
        "captured": "inner"
    }
    assert data["children"]["opaque"]["default"] == {"uncaptured": True}


def test_tree_round_trip_uses_sparse_sequence_children():
    tree = ProvenanceNode.mapping()
    tree.assign_source(("items",), [1, 2, 3], Origin(kind="cli"))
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
