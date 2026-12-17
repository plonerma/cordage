import json
from dataclasses import dataclass, field
from datetime import datetime

import pytest
from config_classes import NestedConfig, SimpleConfig

import cordage
from cordage.utils.log import logger
from cordage.utils.provenance import Origin


@pytest.mark.timeout(1)
def test_manifest_loading_config_class_casting(settings):
    def func(config: SimpleConfig):
        pass

    trial = cordage.run(func, args=["--a", "1", "--b", "2"], settings=settings)

    manifest_path = trial.output_dir / "cordage.json"

    assert manifest_path.exists()

    manifest = cordage.load(manifest_path)
    assert isinstance(manifest, cordage.Manifest)
    assert isinstance(manifest.configuration, dict)
    assert manifest.configuration["a"] == 1
    assert manifest.configuration["b"] == "2"

    typed = manifest.typed_config(SimpleConfig)
    assert isinstance(typed, SimpleConfig)
    assert typed.a == 1
    assert typed.b == "2"


def test_defaults_and_provenance_round_trip(settings):
    @dataclass
    class Inner:
        a: int = 1
        b: str = "inner"

    @dataclass
    class Config:
        inner: Inner = field(default_factory=Inner)
        other: int = 2

    def func(config: Config):
        pass

    trial = cordage.run(func, args=[], settings=settings)
    loaded = cordage.load(trial.output_dir)

    assert loaded.manifest_version == 2
    assert loaded.provenance == trial.manifest.provenance
    assert loaded.config() == trial.manifest.config()
    assert loaded.resolved_complete is True
    assert loaded.skipped_fields() == []
    assert loaded.provenance[("inner", "a")].origins == (Origin.default(Inner, "a", "literal"),)
    assert loaded.provenance[("other",)].origins == (Origin.default(Config, "other", "literal"),)

    data = json.loads((trial.output_dir / "cordage.json").read_text())
    assert data["provenance"]["kind"] == "mapping"
    assert list(data["provenance"]["children"]) == sorted(data["provenance"]["children"])
    assert "defaults" not in data


def test_loaded_default_unknown_warns_only_with_defaults(settings, monkeypatch):
    @dataclass
    class Inner:
        x: int = 1

    @dataclass
    class Config:
        inner: Inner = field(default_factory=lambda: Inner(x=9))
        other: int = 2

    def func(config: Config):
        pass

    trial = cordage.run(func, args=[], settings=settings)
    loaded = cordage.load(trial.output_dir)
    warnings: list[str] = []

    def record(message, *args):
        warnings.append(message % args if args else message)

    monkeypatch.setattr(logger, "warning", record)

    loaded.config(include_defaults=False)
    assert not any("default factory" in warning for warning in warnings)

    loaded.config(include_defaults=True)
    assert any("default factory" in warning for warning in warnings)


def test_skipped_fields_and_resolved_complete_after_load(settings):
    @dataclass
    class Inner:
        x: int = 1

    @dataclass
    class Config:
        inner: Inner = field(default_factory=lambda: Inner(x=9))
        other: int = 2

    def func(config: Config):
        pass

    trial = cordage.run(func, args=[], settings=settings)
    loaded = cordage.load(trial.output_dir)

    assert loaded.resolved_complete is False
    assert loaded.skipped_fields() == [("inner",)]


def test_rerun_reproduces_values_after_default_change(settings, tmp_path):
    @dataclass
    class OriginalConfig:
        a: int = 1
        label: str = "original"

    @dataclass
    class ChangedConfig:
        a: int = 99
        label: str = "changed"

    def original(config: OriginalConfig):
        pass

    def changed(config: ChangedConfig):
        pass

    trial = cordage.run(original, args=[], settings=settings)
    loaded = cordage.load(trial.output_dir)

    assert loaded.derive_config(include_defaults=False) == {}

    rerun_path = tmp_path / "rerun.json"
    rerun_path.write_text(json.dumps(loaded.derive_config()))

    rerun = cordage.run(changed, args=[str(rerun_path)], settings=settings)
    typed = rerun.manifest.typed_config(ChangedConfig)

    assert typed.a == 1
    assert typed.label == "original"


def test_list_of_dataclass_defaults_round_trip(settings, tmp_path):
    @dataclass
    class Item:
        x: int = 0
        label: str = "inner"

    @dataclass
    class Config:
        items: list[Item] = field(default_factory=list)

    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"items": [{"x": 4}]}))

    def func(config: Config):
        pass

    trial = cordage.run(func, args=[str(config_path)], settings=settings)
    loaded = cordage.load(trial.output_dir)

    assert trial.manifest.config()["items"] == [{"x": 4, "label": "inner"}]
    assert loaded.config()["items"] == [{"x": 4, "label": "inner"}]
    assert loaded.derive_config()["items"] == [{"x": 4, "label": "inner"}]
    assert loaded.resolved_complete is True
    assert loaded.skipped_fields() == []


def test_rerun_of_list_defaults_keeps_original_values(settings, tmp_path):
    @dataclass
    class Item:
        x: int = 0
        label: str = "original"

    @dataclass
    class Config:
        items: list[Item] = field(default_factory=list)

    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"items": [{"x": 4}]}))

    def original(config: Config):
        pass

    trial = cordage.run(original, args=[str(config_path)], settings=settings)
    loaded = cordage.load(trial.output_dir)

    @dataclass
    class ChangedItem:
        x: int = 0
        label: str = "changed"

    @dataclass
    class ChangedConfig:
        items: list[ChangedItem] = field(default_factory=list)

    def changed(config: ChangedConfig):
        pass

    rerun_path = tmp_path / "rerun.json"
    rerun_path.write_text(json.dumps(loaded.derive_config()))
    rerun = cordage.run(changed, args=[str(rerun_path)], settings=settings)

    assert rerun.manifest.typed_config(ChangedConfig).items[0].label == "original"


def test_trial_series_loading(settings, resources_path, capsys):
    def func(config: NestedConfig, cordage_trial: cordage.Trial):
        cordage_trial.manifest.add_tag(config.alpha.b)

        logger.warning("Trial with alpha.b=%s", config.alpha.b)

    config_file = resources_path / "series_list.yml"

    cordage.run(func, args=[str(config_file)], settings=settings)

    series = cordage.scan(settings.base_output_dir)[0]

    assert isinstance(series, cordage.Manifest)
    assert series.is_series

    members = series.members()
    assert len(members) == 5
    assert all(isinstance(trial, cordage.Manifest) for trial in members)

    # test log stream
    captured = capsys.readouterr()

    i = 0

    for captured_line in captured.err.strip().split("\n"):
        assert f"Trial with alpha.b=b{i}" not in captured_line

        if f"Trial with alpha.b=b{i + 1}" in captured_line:
            i += 1

    assert i == 5

    # after loading the series trials, the configs are merely nested
    # dictionaries
    for i, trial in enumerate(members):
        config = trial.configuration

        assert config["alpha"]["b"] == f"b{i + 1}"
        assert trial.has_tag(f"b{i + 1}")

        assert isinstance(trial.start_time, datetime)

        # test logging was performed correctly
        log_path = trial.output_dir / settings.logging_filename
        assert log_path.exists()

        with log_path.open("r") as fp:
            log_lines = list(fp)

            for j in range(3):
                expected_log_partial = f"Trial with alpha.b=b{j + 1}"

                if i == j:
                    assert any(expected_log_partial in line for line in log_lines)
                else:
                    assert not any(expected_log_partial in line for line in log_lines)


def test_trial_series_loading_with_config_class(settings, resources_path):
    def func(config: NestedConfig, cordage_trial: cordage.Trial):
        cordage_trial.manifest.add_tag(config.alpha.b)

        logger.warning("Trial with alpha.b=%s", config.alpha.b)

    config_file = resources_path / "series_list.yml"

    series = cordage.run(func, args=[str(config_file)], settings=settings)

    output_dir = series.output_dir

    series = cordage.load(output_dir)

    assert isinstance(series, cordage.Manifest)
    assert series.is_series

    members = series.members()
    assert len(members) == 5

    for i, trial in enumerate(members):
        config = trial.typed_config(NestedConfig)
        assert isinstance(config, NestedConfig)
        assert config.alpha.b == f"b{i + 1}"


def test_scan_lists_series_only(settings, resources_path):
    """A series and its trials must not both appear (no duplicates)."""

    def func(config: NestedConfig, cordage_trial: cordage.Trial):
        pass

    config_file = resources_path / "series_list.yml"

    cordage.run(func, args=[str(config_file)], settings=settings)

    experiments = cordage.scan(settings.base_output_dir)

    assert len(experiments) == 1
    assert experiments[0].is_series


def _two_runs(settings, func):
    """Run twice, returning the two output dirs."""
    exp1 = cordage.run(func, args=[], settings=settings)
    exp2 = cordage.run(func, args=[], settings=settings)
    return exp1.output_dir, exp2.output_dir


def test_scan_errors_warn_skips_broken(settings, caplog):
    def func(config: SimpleConfig):
        pass

    _, broken_dir = _two_runs(settings, func)
    (broken_dir / "cordage.json").write_text("{ not json")

    with caplog.at_level("WARNING", logger="cordage"):
        experiments = cordage.scan(settings.base_output_dir, errors="warn")

    assert len(experiments) == 1
    assert "Couldn't load" in caplog.text


def test_scan_errors_skip_is_silent(settings, caplog):
    def func(config: SimpleConfig):
        pass

    _, broken_dir = _two_runs(settings, func)
    (broken_dir / "cordage.json").write_text("{ not json")

    with caplog.at_level("WARNING", logger="cordage"):
        experiments = cordage.scan(settings.base_output_dir, errors="skip")

    assert len(experiments) == 1
    assert "Couldn't load" not in caplog.text


def test_scan_errors_raise(settings):
    def func(config: SimpleConfig):
        pass

    _, broken_dir = _two_runs(settings, func)
    (broken_dir / "cordage.json").write_text("{ not json")

    with pytest.raises(cordage.exceptions.ManifestLoadError) as excinfo:
        cordage.scan(settings.base_output_dir, errors="raise")

    assert broken_dir.name in str(excinfo.value)
    assert excinfo.value.__cause__ is not None


def test_load_missing_manifest_raises_manifest_load_error(tmp_path):
    with pytest.raises(cordage.exceptions.ManifestLoadError) as excinfo:
        cordage.load(tmp_path / "does_not_exist")

    assert "does_not_exist" in str(excinfo.value)


def test_load_broken_manifest_raises_manifest_load_error(settings):
    def func(config: SimpleConfig):
        pass

    exp = cordage.run(func, args=[], settings=settings)
    exp.output_dir.joinpath("cordage.json").write_text("{ not json")

    with pytest.raises(cordage.exceptions.ManifestLoadError) as excinfo:
        cordage.load(exp.output_dir)

    assert excinfo.value.__cause__ is not None


def test_scan_rejects_invalid_errors(settings):
    with pytest.raises(ValueError, match="errors"):
        cordage.scan(settings.base_output_dir, errors="invalid_value")  # ty: ignore[invalid-argument-type]
