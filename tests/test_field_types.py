import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Literal

import pytest
from config_classes import LongConfig as Config

import cordage
import cordage.exceptions


def test_simple_config(settings):
    def func(config: Config):
        """short_function_description

        long_description

        :param config: Configuration to use.
        """
        assert config.a == 1
        assert isinstance(config.b, Path)
        assert config.c == "test"

    cordage.run(func, args=["--a", "1", "--b", "~"], settings=settings)


def test_loading(settings, resources_path):
    def func(config: Config):
        assert config.a == 1
        assert isinstance(config.b, Path)
        assert config.c == "some_other_value"

    config_file = resources_path / "simple_a.toml"

    cordage.run(func, args=[str(config_file), "--c", "some_other_value"], settings=settings)


def test_literal_fields(settings, resources_path):
    def func(config: Config):
        pass

    config_file = resources_path / "simple_b.json"

    with pytest.raises(cordage.exceptions.InvalidValueError):
        cordage.run(func, args=[str(config_file)], settings=settings)


def test_tuple_length_fields(settings, resources_path):
    def func(config: Config):
        pass

    config_file = resources_path / "simple_c.toml"

    with pytest.raises(cordage.exceptions.InvalidValueError):
        cordage.run(func, args=[str(config_file)], settings=settings)


def test_valid_mixed_tuple(settings, resources_path):
    def func(config: Config):
        pass

    config_file = resources_path / "simple_d.json"

    cordage.run(func, args=[str(config_file)], settings=settings)


def test_invalid_mixed_tuple(settings, resources_path):
    def func(config: Config):
        pass

    config_file = resources_path / "simple_e.toml"

    with pytest.raises(cordage.exceptions.InvalidValueError):
        cordage.run(func, args=[str(config_file)], settings=settings)


def test_valid_optional(settings, resources_path):
    def func(config: Config):
        pass

    config_file = resources_path / "simple_f.json"

    cordage.run(func, args=[str(config_file)], settings=settings)


def test_non_init_field(settings):
    @dataclass
    class NonInitConfig:
        a: int
        b: float = field(init=False)

        def __post_init__(self):
            self.b = float(self.a)

    def func(config: NonInitConfig):
        assert int(config.b) == config.a

    cordage.run(func, args=["--a", "2"], settings=settings)

    # Invoking the command with b should make the parser exit
    with pytest.raises(cordage.exceptions.InvalidValueError):
        cordage.run(func, args=["--a", "2", "--b", "3"], settings=settings)


def test_non_init_union_field(settings):
    @dataclass
    class NonInitConfig:
        a: int
        b: float | int | None = field(init=False)

        def __post_init__(self):
            if self.a > 4:
                self.b = float(self.a)
            elif self.a > 0:
                self.b = self.a
            else:
                self.b = None

    def func(config: NonInitConfig):
        if config.a > 4:
            assert isinstance(config.b, float)
        elif config.a <= 0:
            assert config.b is None

    cordage.run(func, args=["--a", "2"], settings=settings)
    cordage.run(func, args=["--a", "-1"], settings=settings)

    # Invoking the command with b should make the parser exit
    with pytest.raises(cordage.exceptions.InvalidValueError):
        cordage.run(func, args=["--a", "2", "--b", "3"], settings=settings)


def test_non_init_field_series(settings, resources_path):
    @dataclass
    class NonInitConfig:
        a: int = -1
        b: float = field(init=False)

        def __post_init__(self):
            self.b = float(self.a)

    def func(config: NonInitConfig):
        assert int(config.b) == config.a

    cordage.run(
        func,
        args=[
            str(resources_path / "series_simple.yaml"),
        ],
        settings=settings,
    )


def test_non_init_optional_field(settings):
    # dacite#244 (fixed in 1.9.3): an init=False field with a
    # default_factory must not be overwritten by from_dict. The sibling
    # case (init=False with no default and an Optional type) is still
    # unhandled upstream: dacite overwrites __post_init__ with None.
    @dataclass
    class NonInitConfig:
        a: int
        b: float | None = field(init=False, default_factory=lambda: 0.0)

        def __post_init__(self):
            self.b = float(self.a)

    def func(config: NonInitConfig):
        assert config.b is not None
        assert int(config.b) == config.a

    cordage.run(func, args=["--a", "2"], settings=settings)

    # Invoking the command with b should make the parser exit
    with pytest.raises(cordage.exceptions.InvalidValueError):
        cordage.run(func, args=["--a", "2", "--b", "3"], settings=settings)


class StrMethod(str, Enum):
    A = "a"
    B = "b"


class Method(Enum):
    A = 1
    B = 2


@dataclass
class StrEnumConfig:
    method: StrMethod = StrMethod.A


@dataclass
class EnumConfig:
    method: Method = Method.A


@dataclass
class OptionalIntConfig:
    a: int | None = None


@dataclass
class LiteralUnionConfig:
    key: Literal["a"] | Literal["b"] | Literal["C"]


@dataclass
class LiteralSetConfig:
    key: Literal["a", "b", "C"]


@dataclass
class MixedLiteralConfig:
    key: Literal["a"] | Literal[1] | Literal["c"] = 1


@dataclass
class OptionalLiteralConfig:
    key: Literal["a"] | Literal["b"] | None


@pytest.mark.parametrize(
    ("config_cls", "field", "valid_args", "expected", "expected_type"),
    [
        (StrEnumConfig, "method", ["--method", "B"], StrMethod.B, StrMethod),
        (EnumConfig, "method", ["--method", "B"], Method.B, Method),
        (OptionalIntConfig, "a", ["--a", "1"], 1, int),
        (LiteralUnionConfig, "key", ["--key", "a"], "a", str),
        (LiteralSetConfig, "key", ["--key", "a"], "a", str),
        (MixedLiteralConfig, "key", [], 1, int),
        (OptionalLiteralConfig, "key", [], None, type(None)),
    ],
    ids=[
        "str-enum",
        "enum",
        "optional-int",
        "literal-union",
        "literal-set",
        "mixed-literal",
        "optional-literal",
    ],
)
def test_field_type_parsing(settings, config_cls, field, valid_args, expected, *, expected_type):
    def f(config):
        value = getattr(config, field)
        assert isinstance(value, expected_type)
        assert value == expected

    cordage.run(f, valid_args, config_cls=config_cls, config_only=True, settings=settings)

    with pytest.raises(cordage.exceptions.InvalidValueError):
        cordage.run(
            f,
            [f"--{field}", "unknown"],
            config_cls=config_cls,
            config_only=True,
            settings=settings,
        )


def test_enum_config_value_round_trips_through_dacite_value(settings):
    """Store the value dacite reads, not the enum name."""

    def func(config: EnumConfig):
        pass

    trial = cordage.run(func, ["--method", "B"], settings=settings)
    raw = json.loads((trial.output_dir / "cordage.json").read_text())

    assert raw["configuration"]["method"] == 2

    loaded = cordage.load(trial.output_dir)
    assert loaded.typed_config(EnumConfig).method is Method.B


def test_union(settings, capfd):
    @dataclass
    class Config:
        ambigous_union: str | int | None = None
        clear_union: str | None = None

    def f(config: Config):
        pass

    cordage.run(f, [], config_only=True, settings=settings)

    with pytest.raises(SystemExit):
        cordage.run(
            f,
            args=["--help"],
            settings=settings,
        )

    out, _ = capfd.readouterr()

    assert "ambigous_union" not in out
    assert "clear_union" in out


def test_floats(settings, resources_path):
    @dataclass
    class FloatConfig:
        a: float
        b: float
        c: float

    def f(config: FloatConfig):
        assert isinstance(config.a, float)
        assert config.a == 1e-2
        assert isinstance(config.b, float)
        assert config.b == 1e-1
        assert isinstance(config.c, float)
        assert config.c == 1e-0

    cordage.run(
        f,
        [str(resources_path / "simple_g.yaml")],
        config_only=True,
        settings=settings,
    )


def test_unresolved_type(settings):
    @dataclass
    class Config:
        count: "int" = 1
        name: str = "control"

    def run(config: Config):
        assert config.count == 3

    cordage.run(
        run,
        ["--count", "3"],
        config_only=True,
        settings=settings,
    )
