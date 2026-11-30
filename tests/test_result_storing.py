import json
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

    pattern = r"WARNING.+Dropping non-serializable value at result .*SomeObject"

    assert re.search(pattern, captured.err, re.MULTILINE) is not None
    assert "result" not in json.loads(manifest_path.read_text())


def test_result_dropped_leaf_by_leaf(settings, capsys):
    """Unserializable leaves are dropped, not written as null."""

    class NotSerializable:
        pass

    def func(config: Config, cordage_trial):  # noqa: ARG001
        return {
            "keep": [1, "two", {"nested": "ok", "drop": NotSerializable()}],
            "drop": NotSerializable(),
            3: "non-string-key",
        }

    trial = cordage.run(func, args=[], settings=settings)
    output = json.loads((trial.output_dir / "cordage.json").read_text())

    assert output["result"]["keep"] == [1, "two", {"nested": "ok"}]
    assert "drop" not in output["result"]
    assert 3 not in output["result"]
    assert "3" not in output["result"]

    err = capsys.readouterr().err
    assert "result.drop" in err
    assert "result.keep[2].drop" in err


def test_result_dropped_from_list(settings):
    class NotSerializable:
        pass

    def func(config: Config, cordage_trial):  # noqa: ARG001
        return [1, NotSerializable(), "two"]

    trial = cordage.run(func, args=[], settings=settings)
    output = json.loads((trial.output_dir / "cordage.json").read_text())

    assert output["result"] == [1, "two"]
