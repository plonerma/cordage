"""Tests for the shared config field path parser and writer."""

import pytest

from cordage.exceptions import CordageError, PathParseError
from cordage.utils.field_path import ConfigFieldPath, format_field_path, parse_field_path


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
    assert parse_field_path(text) == ConfigFieldPath(path)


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
    assert format_field_path(path) == text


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
        parse_field_path(text)


def test_path_error_is_cordage_error():
    assert issubclass(PathParseError, CordageError)


def test_config_field_path_str_uses_writer():
    path = ConfigFieldPath(("items", 0, "label"))
    assert str(path) == "items[0].label"
    assert repr(path) == "ConfigFieldPath('items[0].label')"


def test_parse_format_round_trip():
    paths = [
        ConfigFieldPath(("items", 0, "nested", 2, "label")),
        ConfigFieldPath(("a.b", "x[y]", "a\\b", 7)),
    ]
    for path in paths:
        assert parse_field_path(format_field_path(path)) == path
