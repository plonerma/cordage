import dataclasses
import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

import cordage
from cordage import Settings
from cordage.utils.plain_value_conversion import to_dict


def test_settings(settings: "DataclassInstance"):
    assert dataclasses.is_dataclass(settings)

    json.dumps(to_dict(settings))


def test_format_string_validation(settings):
    # This should be valid
    _ = Settings()

    with pytest.raises(cordage.exceptions.InvalidValueError):
        _ = dataclasses.replace(settings, output_dir_format="{non_existing_field}")

    _ = dataclasses.replace(settings, output_dir_format="{collision_suffix}")

    with pytest.raises(cordage.exceptions.InvalidValueError):
        _ = dataclasses.replace(settings, output_dir_format="{function:%Y}")


@dataclasses.dataclass
class OuterConfig:
    value: int = 1


@dataclasses.dataclass
class InnerConfig:
    value: int = 1


def nested_func(config: InnerConfig):
    return {"ok": True, "value": config.value}


def _manifest(run_dir: Path) -> dict:
    with (run_dir / "cordage.json").open() as f:
        return json.load(f)


def test_nested_run_inherits_outer_settings(settings):
    settings = dataclasses.replace(settings, output_dir_format="parent{collision_suffix}")

    def outer_func(config: OuterConfig):
        inner = cordage.run(nested_func, args=["--value", "1"])
        return {"inner_dir": str(inner.output_dir), "value": config.value}

    outer = cordage.run(
        outer_func, args=["--value", "1"], config_cls=OuterConfig, settings=settings
    )

    inner_dir = Path(outer.result["inner_dir"])

    outer_meta = _manifest(outer.output_dir)
    inner_meta = _manifest(inner_dir)

    assert inner_meta["settings"]["base_output_dir"] == str(settings.base_output_dir)
    assert inner_meta["settings"]["base_output_dir"] == outer_meta["settings"]["base_output_dir"]
    assert inner_dir.parent == settings.base_output_dir
    assert inner_meta["parent_dir"] == str(outer.output_dir)  # already works today


def test_explicit_nested_settings_still_wins(settings, tmp_path):
    settings = dataclasses.replace(settings, output_dir_format="parent{collision_suffix}")

    other = dataclasses.replace(
        cordage.Settings(out="json"),
        base_output_dir=tmp_path / "other-base",
        output_dir_format="explicit{collision_suffix}",
    )

    def outer_with_explicit(config: OuterConfig):
        inner = cordage.run(
            nested_func,
            args=["--value", "1"],
            settings=other,
        )
        return {"inner_dir": str(inner.output_dir), "value": config.value}

    outer = cordage.run(
        outer_with_explicit,
        args=["--value", "1"],
        config_cls=OuterConfig,
        settings=settings,
    )
    inner_meta = _manifest(Path(outer.result["inner_dir"]))
    assert inner_meta["settings"]["base_output_dir"] == str(other.base_output_dir)
