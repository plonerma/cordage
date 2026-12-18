from dataclasses import dataclass
from pathlib import Path
from time import sleep

import pytest
from config_classes import SimpleConfig

import cordage
from cordage import Series, Trial
from cordage.manifest import manifest_path
from cordage.runner import RunContext
from cordage.utils.provenance import Origin


@pytest.mark.timeout(2)
def test_timing(settings):
    def func(config: SimpleConfig, cordage_trial: cordage.Trial):  # noqa: ARG001
        sleep(0.1)

    trial = cordage.run(func, args=[], settings=settings)

    assert trial.manifest.duration.total_seconds() < 0.5
    assert trial.manifest.duration.total_seconds() > 0.08
    assert trial.manifest.status == "complete"

    expected_path = trial.output_dir / "cordage.json"

    assert manifest_path(trial.output_dir, settings) == expected_path
    assert expected_path.exists()

    manifest = cordage.load(expected_path)

    assert manifest.duration.total_seconds() < 0.5
    assert manifest.duration.total_seconds() > 0.08
    assert manifest.status == "complete"


@pytest.mark.timeout(2)
def test_trial_id_collision(settings):
    # Pre-create the default dir and 1009 collisions; the next run
    # must pick `experiment_1011`.
    base = settings.base_output_dir
    (base / "experiment").mkdir(parents=True)
    for i in range(2, 1011):
        (base / f"experiment_{i}").mkdir()

    def func(config: SimpleConfig):
        pass

    trial = cordage.run(func, args=[], settings=settings)

    assert trial.output_dir == base / "experiment_1011"


@pytest.mark.timeout(1)
def test_from_configuration(settings):
    seen = []

    def func(config: SimpleConfig):
        seen.append(config.a)

    context = RunContext(func, settings=settings)

    trial = context.from_configuration(config={"a": 7})

    assert isinstance(trial, Trial)
    context.execute(trial)
    assert seen == [7]
    assert trial.status == cordage.Status.COMPLETE
    assert trial.manifest.provenance[("a",)].last_origin == Origin(kind="api")
    assert dict(trial.manifest.provenance.recorded_defaults()) == {("b",): "test"}
    assert trial.manifest.derive_config() == {"a": 7, "b": "test"}
    assert cordage.load(trial.output_dir).provenance == trial.manifest.provenance

    series = context.from_configuration(base_config={}, series_spec={"a": [1, 2, 3]})

    assert isinstance(series, Series)
    assert len(series) == 3
    context.execute(series)
    assert seen == [7, 1, 2, 3]
    assert series.status == cordage.Status.COMPLETE
    assert series.trials[0].manifest.provenance[("a",)].last_origin == Origin(kind="series")
    assert dict(series.trials[0].manifest.provenance.recorded_defaults()) == {("b",): "test"}


def test_from_configuration_rejects_invalid_config(settings):
    def func(config: SimpleConfig):
        pass

    context = RunContext(func, settings=settings)

    with pytest.raises(TypeError, match="must be a dict"):
        context.from_configuration(config=SimpleConfig())  # ty: ignore[invalid-argument-type]

    with pytest.raises(cordage.exceptions.ConfigConflictError, match="Reserved key"):
        context.from_configuration(config={"output_dir": "somewhere"})


def test_from_configuration_explicit_output_dir(settings, tmp_path):
    def func(config: SimpleConfig):
        pass

    context = RunContext(func, settings=settings)
    manual = tmp_path / "manual"
    trial = context.from_configuration(config={}, output_dir=manual)

    assert trial.manifest.provenance[("output_dir",)].last_origin == Origin(kind="api")
    context.execute(trial)
    assert trial.output_dir == manual


def test_from_configuration_records_generated_output_dir(settings):
    @dataclass
    class ConfigWithOutputDir:
        a: int = 1
        output_dir: Path = Path("default")

    def func(config: ConfigWithOutputDir):
        pass

    context = RunContext(func, settings=settings)
    trial = context.from_configuration(config={})

    assert trial.manifest.provenance[("output_dir",)].last_origin == Origin(kind="generated")


@pytest.mark.timeout(1)
def test_scan_with_relative_path(monkeypatch, tmp_path):
    def func(config: SimpleConfig):
        pass

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    monkeypatch.chdir(run_dir)

    exp = cordage.run(func, args=[])

    output_dir = exp.output_dir.resolve()

    test_dir = tmp_path / "test"
    test_dir.mkdir()
    monkeypatch.chdir(test_dir)

    all_exp = cordage.scan("../run/results")

    assert len(all_exp) == 1
    assert all_exp[0].output_dir is not None
    assert str(all_exp[0].output_dir).startswith("..")
    assert all_exp[0].output_dir.resolve() == output_dir
    assert all_exp[0].result is None


def test_config_only(settings):
    def func(config: SimpleConfig):
        pass

    cordage.run(func, args=[], settings=settings, config_only=True)

    # since no outputdir is assigned, the base dir should not be created
    assert not settings.base_output_dir.exists()


def test_config_only_func_params(settings):
    def func(config: SimpleConfig, output_dir):
        pass

    with pytest.raises(TypeError):
        # function should not need an output_dir
        cordage.run(func, args=[], settings=settings, config_only=True)
