from time import sleep

import pytest
from config_classes import SimpleConfig

import cordage
from cordage import Series, Trial
from cordage.runner import RunContext


@pytest.mark.timeout(2)
def test_timing(settings):
    def func(config: SimpleConfig, cordage_trial: cordage.Trial):  # noqa: ARG001
        sleep(1)

    trial = cordage.run(func, args=[], settings=settings)

    assert trial.manifest.duration.total_seconds() < 1.1
    assert trial.manifest.duration.total_seconds() > 0.9
    assert trial.manifest.status == "complete"

    manifest_path = trial.output_dir / "cordage.json"

    assert trial.manifest_path == manifest_path
    assert manifest_path.exists()

    manifest = cordage.load(manifest_path)

    assert manifest.duration.total_seconds() < 1.1
    assert manifest.duration.total_seconds() > 0.9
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


@pytest.mark.xfail(reason="wip")
@pytest.mark.timeout(1)
def test_from_configuration(settings):
    def func(config: SimpleConfig):
        pass

    context = RunContext(func, settings=settings)

    trial = context.from_configuration(config=SimpleConfig())

    assert isinstance(trial, Trial)
    with trial:
        pass
    assert trial.status == cordage.Status.COMPLETE

    series = context.from_configuration(base_config={}, series_spec={"a": [1, 2, 3]})

    assert isinstance(series, Series)
    assert len(series) == 3
    with series:
        pass
    assert series.status == cordage.Status.COMPLETE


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
