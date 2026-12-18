"""Tests for container-aware value serialization."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path

from cordage.utils.plain_value_conversion import from_dict, to_dict


class Colour(Enum):
    RED = "red"


@dataclass
class Config:
    paths: list[Path]
    tags: set[str]
    when: datetime


def test_paths_in_lists_are_serialized():
    assert to_dict({"paths": [Path("x"), Path("y")]}) == {"paths": ["x", "y"]}


def test_nested_containers_serialize_leaves():
    data = {"items": [{"path": Path("x"), "colour": Colour.RED, "delta": timedelta(seconds=2)}]}
    assert to_dict(data) == {"items": [{"path": "x", "colour": "red", "delta": 2.0}]}


def test_sets_become_sorted_lists():
    assert to_dict({"tags": {"b", "a"}}) == {"tags": ["a", "b"]}


def test_tuples_become_lists():
    assert to_dict({"pair": (1, 2)}) == {"pair": [1, 2]}


def test_config_roundtrip_with_set_and_paths():
    original = Config(
        paths=[Path("x")], tags={"a", "b"}, when=datetime(2026, 1, 1, tzinfo=timezone.utc)
    )
    data = to_dict(original)
    assert data["tags"] == ["a", "b"]
    loaded = from_dict(Config, data)
    assert loaded.paths == [Path("x")]
    assert loaded.tags == {"a", "b"}
    assert loaded.when == original.when
