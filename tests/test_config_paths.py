"""Tests for the config field path parser and writer."""

from pathlib import Path

import pytest

from cordage.exceptions import ConfigConflictError, CordageError, DecodingError, PathParseError
from cordage.manifest import Manifest
from cordage.settings import Settings
from cordage.utils.field_path import ConfigFieldPath
from cordage.utils.nested import nest_items
from cordage.utils.provenance import Captured, Origin, ProvenanceNode


@pytest.mark.parametrize(
    ("text", "path"),
    [
        ("inner.label", ("inner", "label")),
        ("items[0].label", ("items", 0, "label")),
        ("matrix[0][1].x", ("matrix", 0, 1, "x")),
        ("by_key.0", ("by_key", "0")),
        ("items[0]", ("items", 0)),
        (r"by_key.a\.b", ("by_key", "a.b")),
        (r"by_key.a\[0\]", ("by_key", "a[0]")),
        ('by_key.say "hi"', ("by_key", 'say "hi"')),
        (r"a\.b.c", ("a.b", "c")),
        (r"by_key.a\\b", ("by_key", "a\\b")),
        ("", ()),
    ],
)
def test_parse_path(text, path):
    assert ConfigFieldPath.parse(text) == ConfigFieldPath(path)


@pytest.mark.parametrize(
    ("path", "text"),
    [
        (("inner", "label"), "inner.label"),
        (("items", 0, "label"), "items[0].label"),
        (("matrix", 0, 1, "x"), "matrix[0][1].x"),
        (("by_key", "0"), "by_key.0"),
        (("items", 0), "items[0]"),
        (("by_key", "a.b"), r"by_key.a\.b"),
        (("by_key", "a[0]"), r"by_key.a\[0\]"),
        (("by_key", 'say "hi"'), 'by_key.say "hi"'),
        (("a.b", "c"), r"a\.b.c"),
        (("by_key", "a\\b"), r"by_key.a\\b"),
        ((), ""),
    ],
)
def test_format_path(path, text):
    assert ConfigFieldPath(path).format() == text


@pytest.mark.parametrize(
    "text",
    [
        "items[-1]",
        "items[01]",
        "items[abc]",
        "items[]",
        "items[1.5]",
        "items[0]x",
        "a..b",
        "a.",
        ".a",
        "a]b",
        "a\\",
        "a[",
    ],
)
def test_parse_path_rejects_malformed(text):
    with pytest.raises(PathParseError):
        ConfigFieldPath.parse(text)


def test_path_error_is_cordage_error():
    assert issubclass(PathParseError, CordageError)


def test_config_field_path_str_uses_format():
    path = ConfigFieldPath(("items", 0, "label"))
    assert str(path) == "items[0].label"
    assert repr(path) == "ConfigFieldPath('items[0].label')"


def test_parse_format_round_trip():
    paths = [
        ConfigFieldPath(("items", 0, "nested", 2, "label")),
        ConfigFieldPath(("a.b", "x[y]", "a\\b", 7)),
    ]
    for path in paths:
        assert ConfigFieldPath.parse(path.format()) == path


def test_manifest_paths_round_trip():
    tree = ProvenanceNode.mapping()
    tree.record_source(("items",), [{"x": 1}], Origin(kind="file", source=Path("a.json")))
    tree.record_default(ConfigFieldPath.parse("items[0].label"), "inner")
    tree.record_default(ConfigFieldPath.parse(r'by_key."a.b"'), 1)
    manifest = Manifest(
        function="f",
        settings=Settings(),
        configuration={},
        provenance=tree,
    )

    loaded = Manifest.from_dict(manifest.to_dict())

    assert loaded.provenance == tree
    assert loaded.provenance[ConfigFieldPath.parse(r'by_key."a.b"')].default == Captured(1)


def test_manifest_malformed_provenance_raises_decoding_error():
    manifest = Manifest(function="f", settings=Settings(), configuration={})
    data = manifest.to_dict()
    data["provenance"] = {
        "kind": "mapping",
        "origins": [],
        "children": {"bad": {"kind": "unknown"}},
    }

    with pytest.raises(DecodingError):
        Manifest.from_dict(data)


def test_user_keys_use_the_path_grammar():
    assert nest_items([(r"by_key.a\.b", 1)]) == {"by_key": {"a.b": 1}}
    with pytest.raises(ConfigConflictError):
        nest_items([("items[0]", 1)])
