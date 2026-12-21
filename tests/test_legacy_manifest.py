"""Characterization tests for the legacy manifest (cordage.json).

Pins the on-disk format as of v0.0.16 so the legacy writer can be frozen
while the format evolves. These tests describe what the code *does*, not
necessarily what it should do.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest

import cordage
from cordage.utils.plain_value_conversion import to_dict


@dataclass
class SimpleConfig:
    a: int = 42
    b: str = "test"


class Unserializable:
    pass


def _run(settings, func):
    exp = cordage.run(func, args=[], settings=settings)
    assert isinstance(exp, cordage.Trial)
    return exp, json.loads((exp.output_dir / "cordage.json").read_text())


class TestLegacyManifestShape:
    """Exact top-level key set and representative values."""

    def test_top_level_keys(self, settings):
        def func(config: SimpleConfig):
            pass

        _, manifest = _run(settings, func)
        assert set(manifest) == {
            "function",
            "settings",
            "configuration",
            "manifest_version",
            "record_type",
            "output_dir",
            "status",
            "start_time",
            "end_time",
            "result",
            "parent_dir",
            "additional_info",
            "provenance",
        }

    def test_representative_values(self, settings):
        def func(config: SimpleConfig):
            pass

        _, manifest = _run(settings, func)

        assert manifest["function"] == "func"
        assert manifest["manifest_version"] == 2
        assert manifest["status"] == "complete"
        assert manifest["configuration"] == {}
        assert Path(manifest["output_dir"]).is_dir()
        assert manifest["parent_dir"] is None
        assert isinstance(manifest["additional_info"]["process_id"], int)

        start = datetime.fromisoformat(manifest["start_time"])
        end = datetime.fromisoformat(manifest["end_time"])
        assert end >= start

    def test_origin_records_use_a_details_object(self, settings):
        """Pins the on-disk origin shape, including default origins."""

        def func(config: SimpleConfig):
            pass

        _, manifest = _run(settings, func)

        node = manifest["provenance"]["children"]["b"]
        assert node["default"] == {"captured": "test"}
        assert node["origins"] == [
            {
                "kind": "default",
                "details": {
                    "class": f"{SimpleConfig.__module__}.{SimpleConfig.__qualname__}",
                    "field": "b",
                    "mechanism": "literal",
                },
            }
        ]

    def test_configuration_records_only_explicit_values(self, settings):
        """Current behavior: defaults are NOT recorded.

        This pins the pre-resolution behavior so the switch to recording
        the resolved config is visible in diffs.
        """

        def func(config: SimpleConfig):
            pass

        _, manifest = _run(settings, func)
        assert "a" not in manifest["configuration"]
        assert "b" not in manifest["configuration"]


class TestSettingsBlock:
    """The settings block: keys and round-trip."""

    def test_settings_keys(self, settings):
        def func(config: SimpleConfig):
            pass

        _, manifest = _run(settings, func)
        assert set(manifest["settings"]) == {
            "base_output_dir",
            "output_dir_format",
            "overwrite_existing",
            "zero_pad_trial_output_dir",
            "_series_spec_key",
            "_trial_indices_key",
            "_experiment_comment_key",
            "strict_mode",
            "overlap_error",
            "config_only",
            "result_max_inline_bytes",
            "out",
            "manifest_name",
            "prefix",
            "logging_use",
            "logging_to_stream",
            "logging_to_file",
            "logging_filename",
            "capture_user_logs",
            "param_name_config",
            "param_name_output_dir",
            "param_name_trial_object",
        }

    def test_settings_round_trip(self, settings):
        def func(config: SimpleConfig):
            pass

        exp, manifest = _run(settings, func)
        assert manifest["settings"] == to_dict(exp.settings)

        loaded = cordage.load(exp.output_dir / "cordage.json")
        assert loaded.settings.base_output_dir == settings.base_output_dir
        assert loaded.settings.output_dir_format == settings.output_dir_format
        assert loaded.settings.strict_mode == settings.strict_mode


class TestResultSanitization:
    """Result values are sanitized to what JSON can represent."""

    @pytest.mark.parametrize(
        ("returned", "expected"),
        [
            ({"a": 1, "b": "x", "p": Path(".")}, {"a": 1, "b": "x", "p": "."}),
            ({"nan": float("nan")}, {}),
            ({"inf": float("inf")}, {}),
            ({"lst": [1, float("inf"), 3]}, {"lst": [1, 3]}),
            ({"nest": {"nan": float("nan"), "ok": 1}}, {"nest": {"ok": 1}}),
            ({3: "non-string-key", "ok": 1}, {"ok": 1}),
            ({"drop": Unserializable()}, {}),
            ([1, Unserializable(), "two"], [1, "two"]),
        ],
        ids=lambda v: str(v)[:40],
    )
    def test_result_is_sanitized(self, settings, returned, expected):
        def func(config: SimpleConfig):  # noqa: ARG001
            return returned

        _, manifest = _run(settings, func)
        assert manifest["result"] == expected

    def test_unrepresentable_result_is_dropped(self, settings):
        def func(config: SimpleConfig):  # noqa: ARG001
            return float("nan")

        _, manifest = _run(settings, func)
        assert "result" not in manifest


class TestAnnotationsTolerance:
    """annotations.json loads tolerantly."""

    def _experiment(self, settings):
        def func(config: SimpleConfig):
            pass

        exp = cordage.run(func, args=[], settings=settings)
        return exp

    def test_missing_file_loads_empty(self, settings):
        exp = self._experiment(settings)
        # a completed run leaves an annotations.json behind (it always
        # contains at least the comment field); remove it to test
        # absence
        (exp.output_dir / "annotations.json").unlink()
        assert cordage.load(exp.output_dir).annotations == {}

    def test_malformed_file_loads_empty(self, settings, caplog):
        exp = self._experiment(settings)
        (exp.output_dir / "annotations.json").write_text("{ not json")

        with caplog.at_level("WARNING", logger="cordage"):
            loaded = cordage.load(exp.output_dir)

        assert loaded.annotations == {}

    def test_non_dict_file_loads_empty(self, settings):
        exp = self._experiment(settings)
        (exp.output_dir / "annotations.json").write_text("[1, 2, 3]")

        assert cordage.load(exp.output_dir).annotations == {}

    def test_round_trip(self, settings):
        exp = self._experiment(settings)
        path = exp.output_dir / "annotations.json"
        path.write_text(json.dumps({"comment": "hello", "tags": ["a", "b"]}))

        loaded = cordage.load(exp.output_dir)
        assert loaded.annotations == {"comment": "hello", "tags": ["a", "b"]}
