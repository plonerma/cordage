from datetime import datetime

import pytest
from config_classes import NestedConfig, SimpleConfig

import cordage
from cordage import Series, Trial
from cordage.utils.log import logger


@pytest.mark.timeout(1)
def test_manifest_loading_config_class_casting(settings):
    def func(config: SimpleConfig):
        pass

    trial = cordage.run(func, args=["--a", "1", "--b", "2"], settings=settings)

    manifest_path = trial.output_dir / "cordage.json"

    assert manifest_path.exists()

    # try loading as dict
    experiment = cordage.load(manifest_path)
    assert isinstance(experiment, Trial)
    with pytest.raises(AttributeError):
        assert isinstance(experiment.config, dict)
    assert isinstance(experiment.manifest.configuration, dict)
    assert experiment.manifest.configuration["a"] == 1
    assert experiment.manifest.configuration["b"] == "2"

    # try loading with config class
    experiment = cordage.load(manifest_path, config_cls=SimpleConfig)
    assert isinstance(experiment, Trial)
    assert isinstance(experiment.config, SimpleConfig)
    assert experiment.config.a == 1
    assert experiment.config.b == "2"


def test_trial_series_loading(settings, resources_path, capsys):
    def func(config: NestedConfig, cordage_trial: cordage.Trial):
        cordage_trial.manifest.add_tag(config.alpha.b)

        logger.warning("Trial with alpha.b=%s", config.alpha.b)

    config_file = resources_path / "series_list.yml"

    cordage.run(func, args=[str(config_file)], settings=settings)

    series = cordage.scan(settings.base_output_dir)[0]

    assert isinstance(series, Series)

    assert len(series) == 5

    assert all(isinstance(trial, Trial) for trial in series)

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
    for i, trial in enumerate(series):
        with pytest.raises(AttributeError):
            assert isinstance(trial.config, dict)

        config = trial.manifest.configuration

        assert config["alpha"]["b"] == f"b{i + 1}"
        assert trial.manifest.has_tag(f"b{i + 1}")

        assert isinstance(trial.manifest.start_time, datetime)

        # test logging was performed correctly
        assert trial.log_path.exists()

        with trial.log_path.open("r") as fp:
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

    series = cordage.load(output_dir, config_cls=NestedConfig)

    assert isinstance(series, Series)

    assert len(series) == 5

    assert all(isinstance(trial, Trial) for trial in series)

    # after loading the series trials, the configs are merely nested
    # dictionaries
    for i, trial in enumerate(series):
        assert isinstance(trial.config, NestedConfig)
        assert trial.config.alpha.b == f"b{i + 1}"


def test_scan_lists_series_only(settings, resources_path):
    """A series and its trials must not both appear (no duplicates)."""

    def func(config: NestedConfig, cordage_trial: cordage.Trial):
        pass

    config_file = resources_path / "series_list.yml"

    cordage.run(func, args=[str(config_file)], settings=settings)

    experiments = cordage.scan(settings.base_output_dir)

    assert len(experiments) == 1
    assert isinstance(experiments[0], Series)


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
