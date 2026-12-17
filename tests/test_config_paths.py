"""Tests for the config field path parser and writer."""

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from cordage.config_resolution import ConfigSource, load_config_sources, merge_config_sources
from cordage.exceptions import ConfigConflictError, CordageError, DecodingError, PathParseError
from cordage.manifest import Manifest
from cordage.runner import RunContext
from cordage.series_spec import iter_trial_updates, normalize_series_spec
from cordage.settings import Settings
from cordage.utils.field_path import ConfigFieldPath
from cordage.utils.flattening import nest_items
from cordage.utils.provenance import Captured, Origin, ProvenanceNode


@dataclass
class _InnerConfig:
    label: str = "x"


@dataclass
class _NestedConfig:
    inner: _InnerConfig = field(default_factory=_InnerConfig)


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


def test_config_file_keys_use_the_path_grammar(settings, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({r"by_key.a\.b": 1, r"by_key.a\[0\]": 2}))

    inputs = merge_config_sources(
        load_config_sources([path], settings=settings), settings=settings
    )

    assert inputs.base_config == {"by_key": {"a.b": 1, "a[0]": 2}}
    file_origin = Origin(kind="file", source=path)
    assert inputs.origins[("by_key", "a.b")].last_origin == file_origin
    assert inputs.origins[("by_key", "a[0]")].last_origin == file_origin


def test_indexed_config_key_refines_an_earlier_list(settings, tmp_path):
    first = tmp_path / "first.json"
    first.write_text(json.dumps({"items": [{"x": 4}]}))
    second = tmp_path / "second.json"
    second.write_text(json.dumps({"items[0].label": "given"}))

    inputs = merge_config_sources(
        load_config_sources([first, second], settings=settings), settings=settings
    )

    assert inputs.base_config == {"items": [{"x": 4, "label": "given"}]}
    assert inputs.origins[("items", 0, "label")].last_origin == Origin(kind="file", source=second)


def test_cli_destinations_use_the_path_grammar(settings):
    def func(config: _NestedConfig):
        pass

    experiment = RunContext(func, settings=settings).parse_args(["--inner.label", "parsed"])

    assert experiment.manifest.configuration == {"inner": {"label": "parsed"}}
    assert experiment.manifest.provenance[("inner", "label")].last_origin == Origin(kind="cli")


def test_programmatic_keys_use_the_path_grammar(settings):
    def func(config: _NestedConfig):
        pass

    trial = RunContext(func, settings=settings).from_configuration({r"by_key.a\.b": 1})

    assert trial.manifest.configuration == {"by_key": {"a.b": 1}}
    assert trial.manifest.provenance[("by_key", "a.b")].last_origin == Origin(kind="api")


def test_series_spec_keys_use_the_path_grammar():
    assert normalize_series_spec([{r"by_key.a\.b": 1}]) == [{"by_key": {"a.b": 1}}]
    assert list(iter_trial_updates({"by_key": {r"a\.b": [1]}})) == [{"by_key": {"a.b": 1}}]


@pytest.mark.parametrize("kind", ["file", "cli", "api"])
def test_source_malformed_user_key_raises(kind, settings):
    origin = Origin(kind=kind, source=Path("config.json")) if kind == "file" else Origin(kind=kind)

    with pytest.raises(PathParseError):
        ConfigSource.from_data({"items[-1]": 1}, origin, settings=settings)


def test_config_file_malformed_key_raises(settings, tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"items[-1]": 1}))

    with pytest.raises(PathParseError):
        load_config_sources([path], settings=settings)


def test_series_spec_malformed_key_raises():
    with pytest.raises(PathParseError):
        normalize_series_spec([{"items[-1]": 1}])


def test_diagnostics_render_typed_paths_with_the_writer():
    with pytest.raises(ConfigConflictError) as exc:
        nest_items([(("by_key", "a.b"), 1), (("by_key", "a.b"), 2)])

    assert r"by_key.a\.b" in str(exc.value)
