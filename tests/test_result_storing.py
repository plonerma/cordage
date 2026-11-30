import re
from pathlib import Path

from config_classes import SimpleConfig as Config

import cordage
from cordage import Experiment


def test_dict_return_value(settings):
    def func(config: Config, cordage_trial):  # noqa: ARG001
        return {"a": 1, "b": "string", "c": Path(".")}

    trial = cordage.run(func, args=[], settings=settings)

    manifest_path = trial.output_dir / "cordage.json"

    assert manifest_path.exists()

    experiment = Experiment.from_path(manifest_path)
    manifest = experiment.manifest

    return_value = manifest.result

    assert len(return_value) == 3
    assert "a" in return_value
    assert "b" in return_value
    assert "c" in return_value

    assert return_value["a"] == 1
    assert return_value["b"] == "string"
    assert return_value["c"] == "."


def test_path_return_value(settings):
    def func(config: Config, cordage_trial):  # noqa: ARG001
        return {"a": 1, "b": "string", "c": Path(".")}

    trial = cordage.run(func, args=[], settings=settings)

    manifest_path = trial.output_dir / "cordage.json"

    assert manifest_path.exists()

    experiment = Experiment.from_path(manifest_path)
    manifest = experiment.manifest

    return_value = manifest.result

    assert len(return_value) == 3
    assert "a" in return_value
    assert "b" in return_value
    assert "c" in return_value

    assert return_value["a"] == 1
    assert return_value["b"] == "string"
    assert return_value["c"] == "."


def test_float_return_value(settings):
    trial_store: list[cordage.Trial] = []

    def func(config: Config, cordage_trial, trial_store=trial_store):  # noqa: ARG001
        return 0.0

    trial = cordage.run(func, args=[], settings=settings)

    manifest_path = trial.output_dir / "cordage.json"

    assert manifest_path.exists()

    experiment = Experiment.from_path(manifest_path)
    manifest = experiment.manifest

    assert isinstance(manifest.result, float)
    assert manifest.result == 0.0


def test_unserializable_return_value(settings, capsys):
    class SomeObject:
        pass

    def func(config: Config, cordage_trial):  # noqa: ARG001
        return SomeObject()

    trial = cordage.run(func, args=[], settings=settings)

    captured = capsys.readouterr()

    manifest_path = trial.output_dir / "cordage.json"

    assert manifest_path.exists()

    experiment = Experiment.from_path(manifest_path)
    manifest = experiment.manifest

    assert manifest.result is None

    pattern = r"WARNING.+Cannot serialize .+SomeObject object"

    assert re.search(pattern, captured.err, re.MULTILINE) is not None
