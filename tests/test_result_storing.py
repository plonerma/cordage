import json
import re
import threading
from pathlib import Path

import pytest
from config_classes import SimpleConfig as Config

import cordage


def test_dict_return_value(settings):
    def func(config: Config, cordage_trial):  # noqa: ARG001
        return {"a": 1, "b": "string", "c": Path(".")}

    trial = cordage.run(func, args=[], settings=settings)

    manifest_path = trial.output_dir / "cordage.json"

    assert manifest_path.exists()

    manifest = cordage.load(manifest_path)

    return_value = manifest.result

    assert len(return_value) == 3
    assert "a" in return_value
    assert "b" in return_value
    assert "c" in return_value

    assert return_value["a"] == 1
    assert return_value["b"] == "string"
    assert return_value["c"] == "."


def test_float_return_value(settings):
    def func(config: Config, cordage_trial):  # noqa: ARG001
        return 0.0

    trial = cordage.run(func, args=[], settings=settings)

    manifest_path = trial.output_dir / "cordage.json"

    assert manifest_path.exists()

    manifest = cordage.load(manifest_path)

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

    manifest = cordage.load(manifest_path)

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


@pytest.mark.xfail(reason="known bug")
def test_non_deepcopyable_result_is_dropped(settings, caplog):
    """Drop results that cannot be deep-copied."""

    def func(config: Config):  # noqa: ARG001
        return threading.Lock()

    with caplog.at_level("WARNING", logger="cordage"):
        trial = cordage.run(func, args=[], settings=settings)

    assert trial.status == cordage.Status.COMPLETE
    raw = json.loads((trial.output_dir / "cordage.json").read_text())
    assert "result" not in raw
    assert "non-serializable" in caplog.text.lower()
