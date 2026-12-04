from dataclasses import dataclass
from pathlib import Path

import pytest
from config_classes import NestedConfig
from config_classes import SimpleConfig as Config

import cordage
from cordage.utils.nested import get_nested_field, nest_items, set_nested_field
from cordage.utils.serialization import from_file, to_file


@pytest.mark.parametrize("extension", ["toml", "yaml", "yml", "yl", "json"])
def test_different_extensions(tmp_path, extension):
    config_data = {"a": 10, "b": "20"}
    config = Config(a=10, b="20")

    path = tmp_path / f"data.{extension}"

    to_file(config_data, path)
    assert from_file(Config, path) == config

    to_file(config, path)
    assert from_file(Config, path) == config


def test_unknown_extensions(tmp_path):
    config = Config(a=10, b="20")

    path = tmp_path / "data.unknown"

    with pytest.raises(cordage.exceptions.CordageError):
        to_file(config, path)

    with pytest.raises(cordage.exceptions.DecodingError):
        from_file(Config, path)


def test_value_casting(tmp_path):
    @dataclass
    class ComplexConfig:
        data: dict

    config = ComplexConfig({"p": Path("."), "i": 42, "pi": 3.14})

    path = tmp_path / "data.json"

    to_file(config, path)

    loaded = from_file(ComplexConfig, path)

    assert loaded.data["p"] == "."
    assert loaded.data["i"] == 42
    assert loaded.data["pi"] == 3.14


@pytest.mark.parametrize(
    "items",
    [
        [("alpha.a", 1), ("alpha", {"b": 2})],
        [("alpha", {"b": 2}), ("alpha.a", 1)],
    ],
    ids=["dotted-first", "mapping-first"],
)
def test_nest_items_merges_dotted_and_mapping_keys(items):
    """A dotted key and a mapping key describe one tree."""
    assert nest_items(items) == {"alpha": {"a": 1, "b": 2}}


@pytest.mark.parametrize(
    "items",
    [
        [("alpha.a", 1), ("alpha", {"a": 5, "b": 2})],
        [("alpha", {"a": 5, "b": 2}), ("alpha.a", 1)],
    ],
    ids=["dotted-first", "mapping-first"],
)
def test_nest_items_conflicting_leaf_raises(items):
    """A leaf spelled twice in one source is an error."""
    with pytest.raises(cordage.exceptions.ConfigConflictError) as exc:
        nest_items(items)

    assert "alpha.a" in str(exc.value)


@pytest.mark.parametrize(
    "items",
    [
        [("alpha", {"a.b": 1}), ("alpha.a", {"b": 2})],
        [("alpha.a", {"b": 2}), ("alpha", {"a.b": 1})],
    ],
    ids=["mapping-first", "dotted-first"],
)
def test_nest_items_conflict_inside_mapping_raises(items):
    """Dots inside mappings count as paths for duplicate detection."""
    with pytest.raises(cordage.exceptions.ConfigConflictError) as exc:
        nest_items(items)

    assert "alpha.a.b" in str(exc.value)


def test_nest_items_same_value_duplicate_raises():
    """Even identical values cannot set one path twice."""
    with pytest.raises(cordage.exceptions.ConfigConflictError):
        nest_items([("alpha", {"a": 1}), ("alpha.a", 1)])


def test_nest_items_scalar_blocking_dotted_key_raises():
    """A scalar where a dotted key needs a mapping is an error."""
    with pytest.raises(cordage.exceptions.ConfigConflictError):
        nest_items([("alpha", 5), ("alpha.a", 1)])


def test_nested_value_retrieval(settings):
    def func(config: NestedConfig):
        with pytest.warns(DeprecationWarning, match="get_nested_field"):
            assert get_nested_field(config, "alpha.a") == 42

        with pytest.warns(DeprecationWarning, match="set_nested_field"):
            set_nested_field(config, "alpha.a", 123)

        with pytest.warns(DeprecationWarning, match="get_nested_field"):
            assert get_nested_field(config, "alpha.a") == 123

    cordage.run(func, ["--alpha.a", "42", "--beta.a", "c_value"], settings=settings)


def test_write_to_directory_raises_cordage_error(tmp_path):
    config = Config(a=10, b="20")

    with pytest.raises(cordage.exceptions.CordageError):
        to_file(config, tmp_path)
