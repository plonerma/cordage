"""Tests for cordage.store (manifest/annotation persistence)."""

import json
from dataclasses import dataclass

import pytest

import cordage
from cordage.exceptions import CordageError, DecodingError
from cordage.manifest import Manifest
from cordage.settings import Settings
from cordage.store import (
    load_annotations,
    load_manifest,
    manifest_path,
    save_annotations,
    save_manifest,
)


def test_manifest_roundtrip(tmp_path):
    out = tmp_path / "run"
    manifest = Manifest(
        function="train",
        settings=Settings(base_output_dir=tmp_path),
        configuration={"a": 1},
        output_dir=out,
    )
    save_manifest(manifest)

    loaded = load_manifest(manifest_path(out))
    assert loaded.function == "train"
    assert loaded.configuration == {"a": 1}
    assert loaded.output_dir == out


def test_load_manifest_accepts_directory(tmp_path):
    out = tmp_path / "run"
    manifest = Manifest(
        function="train",
        settings=Settings(base_output_dir=tmp_path),
        configuration={},
        output_dir=out,
    )
    save_manifest(manifest)

    loaded = load_manifest(out)
    assert loaded.function == "train"


def test_load_annotations_missing(tmp_path):
    assert load_annotations(tmp_path / "annotations.json") == {}


def test_load_annotations_invalid_json(tmp_path, caplog):
    path = tmp_path / "annotations.json"
    path.write_text("{ not json")

    with caplog.at_level("WARNING", logger="cordage"):
        assert load_annotations(path) == {}

    assert "annotations" in caplog.text.lower()


def test_load_annotations_non_dict(tmp_path):
    path = tmp_path / "annotations.json"
    path.write_text("[1, 2, 3]")

    assert load_annotations(path) == {}


def test_annotations_roundtrip(tmp_path):
    path = tmp_path / "annotations.json"
    save_annotations(path, {"comment": "hello", "tags": ["a", "b"]})
    assert load_annotations(path) == {"comment": "hello", "tags": ["a", "b"]}


def test_save_annotations_leaves_no_tmp_files(tmp_path):
    path = tmp_path / "annotations.json"
    save_annotations(path, {"comment": "x"})
    assert [p.name for p in tmp_path.iterdir()] == ["annotations.json"]


def test_experiment_annotations_survive_run(settings):
    @dataclass
    class Config:
        a: int = 1

    def func(config: Config):
        pass

    exp = cordage.run(func, args=[], settings=settings)
    exp.add_tag("my-tag")
    exp.comment = "hello #world"
    exp.save_annotations()

    assert json.loads((exp.output_dir / "annotations.json").read_text())["tags"] == ["my-tag"]


def test_load_manifest_invalid_json(tmp_path):
    path = tmp_path / "cordage.json"
    path.write_text("{ not json ]")

    with pytest.raises(DecodingError) as exc_info:
        load_manifest(path)

    assert "cordage.json" in str(exc_info.value)


def test_load_manifest_non_mapping_json(tmp_path):
    path = tmp_path / "cordage.json"
    path.write_text("[1, 2, 3]")

    with pytest.raises(DecodingError):
        load_manifest(path)


def test_load_manifest_missing_file(tmp_path):
    with pytest.raises(CordageError) as exc_info:
        load_manifest(tmp_path / "does_not_exist.json")

    assert "does_not_exist.json" in str(exc_info.value)
    assert not isinstance(exc_info.value, DecodingError)


def test_manifest_written_with_version(tmp_path):
    out = tmp_path / "run"
    manifest = Manifest(
        function="train",
        settings=Settings(base_output_dir=tmp_path),
        configuration={"a": 1},
        output_dir=out,
    )
    save_manifest(manifest)

    raw = json.loads(manifest_path(out).read_text())
    assert raw["manifest_version"] == 1


def test_load_manifest_roundtrip_keeps_version(tmp_path):
    out = tmp_path / "run"
    manifest = Manifest(
        function="train",
        settings=Settings(base_output_dir=tmp_path),
        configuration={"a": 1},
        output_dir=out,
    )
    save_manifest(manifest)

    loaded = load_manifest(manifest_path(out))
    assert loaded.manifest_version == 1


def _write_manifest(tmp_path, mutate):
    out = tmp_path / "run"
    manifest = Manifest(
        function="train",
        settings=Settings(base_output_dir=tmp_path),
        configuration={},
        output_dir=out,
    )
    data = manifest.to_dict()
    mutate(data)
    path = tmp_path / "cordage.json"
    path.write_text(json.dumps(data))
    return path


def test_load_manifest_missing_version_rejected(tmp_path):
    path = _write_manifest(tmp_path, lambda d: d.pop("manifest_version"))

    with pytest.raises(DecodingError):
        load_manifest(path)


def test_load_manifest_unsupported_version_rejected(tmp_path):
    path = _write_manifest(tmp_path, lambda d: d.update({"manifest_version": 2}))

    with pytest.raises(DecodingError):
        load_manifest(path)


def test_load_manifest_non_integer_version_rejected(tmp_path):
    for bad in ("1", True, None, 1.5):
        path = _write_manifest(tmp_path, lambda d, v=bad: d.update({"manifest_version": v}))

        with pytest.raises(DecodingError):
            load_manifest(path)
