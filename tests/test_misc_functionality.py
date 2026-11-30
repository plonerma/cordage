from time import sleep

import pytest
from config_classes import SimpleConfig

import cordage
from cordage import Experiment, Series, Trial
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

    experiment = Experiment.from_path(manifest_path)
    manifest = experiment.manifest

    assert manifest.duration.total_seconds() < 1.1
    assert manifest.duration.total_seconds() > 0.9
    assert manifest.status == "complete"


@pytest.mark.timeout(60)
def test_trial_id_collision(settings):
    trial_store: list[cordage.Trial] = []

    def func(config: SimpleConfig, cordage_trial: cordage.Trial, trial_store=trial_store):  # noqa: ARG001
        trial_store.append(cordage_trial)

    for _ in range(1010):
        cordage.run(func, args=[], settings=settings)

    assert str(trial_store[7].output_dir).endswith("_08")
    assert str(trial_store[42].output_dir).endswith("_43")
    assert str(trial_store[123].output_dir).endswith("__0124")
    assert str(trial_store[1009].output_dir).endswith("__1010")


@pytest.mark.timeout(1)
def test_function_context_from_configuration(settings):
    def func(config: SimpleConfig):
        pass

    context = RunContext(func, settings=settings)

    trial = context.from_configuration(config=SimpleConfig())

    assert isinstance(trial, Trial)

    series = context.from_configuration(base_config={}, series_spec={"a": [1, 2, 3]})

    assert isinstance(series, Series)

    assert len(series) == 3


@pytest.mark.timeout(1)
def test_output_dir_path_correction(monkeypatch, tmp_path):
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

    all_exp = Experiment.all_from_path("../run/results")

    assert len(all_exp) == 1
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
