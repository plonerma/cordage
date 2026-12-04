from dataclasses import dataclass, replace
from pathlib import Path

import pytest

import cordage


@dataclass
class ConfigWithoutOutputDir:
    a: int
    b: str


@pytest.mark.parametrize("output_dir_type", [Path, str], ids=["path", "str"])
def test_func_output_dir_uses_annotated_type(settings, output_dir_type):
    def func(config: ConfigWithoutOutputDir, output_dir: output_dir_type):
        assert config.a == 1
        assert config.b == "test"
        assert isinstance(output_dir, output_dir_type)
        if output_dir_type is Path:
            assert output_dir.exists()

    cordage.run(func, args=["--a", "1", "--b", "test"], settings=settings)


@pytest.mark.parametrize("output_dir_type", [Path, str], ids=["path", "str"])
def test_config_output_dir_uses_annotated_type(settings, output_dir_type):
    @dataclass
    class ConfigWithOutputDir:
        a: int
        b: str
        output_dir: output_dir_type

    def func(config: ConfigWithOutputDir):
        assert config.a == 1
        assert config.b == "test"
        assert str(config.output_dir) != "default"
        assert isinstance(config.output_dir, output_dir_type)
        assert Path(config.output_dir).exists()

    cordage.run(func, args=["--a", "1", "--b", "test"], settings=settings)


def test_config_and_func_with_output_dir(settings):
    @dataclass
    class ConfigWithOutputDir:
        a: int
        b: str
        output_dir: str

    def func(config: ConfigWithOutputDir, output_dir: Path):
        assert config.a == 1
        assert config.b == "test"
        assert isinstance(config.output_dir, str)
        assert isinstance(output_dir, Path)
        assert str(output_dir) == str(config.output_dir)
        assert config.output_dir != "default"
        assert Path(config.output_dir).exists()
        assert output_dir.exists()

    cordage.run(func, args=["--a", "1", "--b", "test"], settings=settings)


def test_incorrect_output_dir_type(settings):
    @dataclass
    class ConfigWithOutputDir:
        a: int
        b: str
        output_dir: int = 1

    def func(config: ConfigWithOutputDir):
        pass

    with pytest.raises(TypeError):
        cordage.run(func, args=["--a", "1", "--b", "test"], settings=settings)


def test_manual_output_dir_with_config_field(settings):
    @dataclass
    class ConfigWithOutputDir:
        a: int
        b: str
        output_dir: str

    def func(config: ConfigWithOutputDir, output_dir: Path):
        assert isinstance(config.output_dir, str)
        assert isinstance(output_dir, Path)

        assert str(output_dir) == str(config.output_dir)
        assert output_dir.exists()

        assert output_dir == settings.base_output_dir / "test_name"

    cordage.run(
        func,
        args=[
            "--a",
            "1",
            "--b",
            "test",
            "--output_dir",
            str(settings.base_output_dir / "test_name"),
        ],
        settings=settings,
    )


@pytest.mark.parametrize("zero_pad", (True, False))
def test_zero_padding(settings, zero_pad, resources_path):
    @dataclass
    class Config:
        a: int

    def func(config: Config, output_dir: Path):
        if not zero_pad:
            assert output_dir.parts[-1] == str(config.a)
        else:
            assert output_dir.parts[-1] == f"{config.a:02}"

    cordage.run(
        func,
        args=[
            str(resources_path / "series_simple10.yaml"),
        ],
        settings=replace(settings, zero_pad_trial_output_dir=zero_pad),
    )


@pytest.mark.parametrize(
    "output_dir_format",
    [
        "{function}_{collision_suffix}",
        "{start_time:%Y}/{function}{collision_suffix}",
    ],
)
def test_documented_output_dir_format_keys_work(settings, output_dir_format):
    custom = replace(settings, output_dir_format=output_dir_format)

    def func(config: ConfigWithoutOutputDir):
        pass

    trial = cordage.run(func, args=["--a", "1", "--b", "test"], settings=custom)
    expected = output_dir_format.format(
        function="func",
        start_time=trial.manifest.start_time,
        collision_suffix="",
    )

    assert trial.output_dir.relative_to(custom.base_output_dir) == Path(expected)


@pytest.mark.xfail(reason="known bug")
def test_unknown_output_dir_format_key_is_rejected(settings):
    with pytest.raises(cordage.exceptions.InvalidValueError):
        replace(settings, output_dir_format="{status}/run{collision_suffix}")
