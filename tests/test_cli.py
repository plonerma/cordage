import logging
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import pytest
from config_classes import LongConfig, SimpleConfig

import cordage
from cordage.cli import is_bool_literal
from cordage.runner import RunContext

log = logging.getLogger(__name__)


@dataclass
class BoolLiteralConfig:
    flag: Literal[True, False] = True


@dataclass
class IntLiteralConfig:
    n: Literal[0, 1] = 0


@dataclass
class RecursiveConfig:
    name: str = "x"
    child: "RecursiveConfig | None" = None


@dataclass
class RecursiveA:
    b: "RecursiveB | None" = None


@dataclass
class RecursiveB:
    a: "RecursiveA | None" = None


def test_manual_output_dir_without_config_field(settings, tmp_path):
    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(
        func,
        args=["--output_dir", str(tmp_path / "some_specific_output_dir")],
        settings=settings,
    )

    assert experiment.output_dir == tmp_path / "some_specific_output_dir"


def test_manual_output_dir_for_series(settings, tmp_path, resources_path):
    def func(config: SimpleConfig, cordage_trial, output_dir):  # noqa: ARG001
        assert "trial_index" in cordage_trial.manifest.additional_info
        assert output_dir == tmp_path / "some_specific_output_dir" / str(
            cordage_trial.manifest.additional_info["trial_index"]
        )

    cordage.run(
        func,
        args=[
            "--output_dir",
            str(tmp_path / "some_specific_output_dir"),
            str(resources_path / "series_simple.yaml"),
        ],
        settings=settings,
    )


def test_help(capfd, settings):
    def func(config: LongConfig):  # noqa: ARG001
        """short_function_description

        long_description

        :param config: Configuration to use.
        """
        msg = "This should not be executed."
        raise RuntimeError(msg)

    with pytest.raises(SystemExit):
        cordage.run(func, args=["--help"], settings=settings)

    out, _ = capfd.readouterr()

    log.info("Captured log:\n%s", out)

    assert "a_help_str" in out
    assert "correct_help_text" in out
    assert "wrong_help_text" not in out
    assert ":param" not in out

    assert "short_function_description" in out
    assert "long_description" not in out
    assert "config_description" not in out

    first_line = out.split("\n")[0]

    assert "[config_file ...]" in first_line
    assert "<configuration options to overwrite>" in first_line


def test_explicit_description(capfd, settings):
    def func(config: LongConfig):  # noqa: ARG001
        msg = "This should not be executed."
        raise RuntimeError(msg)

    with pytest.raises(SystemExit):
        cordage.run(func, args=["--help"], settings=settings, description="EXPLICIT_DESCRIPTION")

    out, _ = capfd.readouterr()

    assert "EXPLICIT_DESCRIPTION" in out


def test_unresolvable_annotation_is_excluded_from_cli(settings):
    """Unresolvable annotations are skipped, not fatal."""

    @dataclass
    class BrokenConfig:
        a: int = 1
        broken: "DoesNotExist" = "x"  # noqa: F821  # ty: ignore[unresolved-reference]

    def func(config: BrokenConfig):
        raise NotImplementedError

    context = RunContext(func, settings=settings)

    help_text = context.argument_parser.format_help()
    assert "--a" in help_text
    assert "--broken" not in help_text


@pytest.mark.parametrize(
    ("args", "expected"),
    [([], True), (["--flag"], True), (["--not-flag"], False)],
    ids=["default", "flag", "not-flag"],
)
def test_bool_literal_uses_toggle_flags(settings, args, expected):
    def func(config: BoolLiteralConfig):
        assert config.flag is expected

    cordage.run(func, args, config_cls=BoolLiteralConfig, config_only=True, settings=settings)


def test_unset_options_are_omitted_from_namespace(settings):
    @dataclass
    class BooleanConfig:
        flag: bool = False

    def func(config: BooleanConfig):
        pass

    parser = RunContext(func, settings=settings, config_cls=BooleanConfig).argument_parser

    empty = vars(parser.parse_args([]))
    assert "flag" not in empty
    assert "." not in empty

    assert vars(parser.parse_args(["--flag"]))["flag"] is True
    assert vars(parser.parse_args(["--not-flag"]))["flag"] is False
    assert vars(parser.parse_args(["config.json"]))["."] == [Path("config.json")]


@pytest.mark.parametrize(
    "arg_type",
    [
        Literal[True, False],
        Literal[False, True],
        Literal[True, False, True],
    ],
    ids=["true-first", "false-first", "duplicate"],
)
def test_bool_literal_check_accepts_both_boolean_values(arg_type):
    assert is_bool_literal(arg_type)


@pytest.mark.parametrize(
    "arg_type",
    [
        Literal[0, 1],
        Literal[1, 0],
        Literal[True],
        Literal[True, 1],
        bool,
    ],
    ids=["int-0-1", "int-1-0", "only-true", "mixed", "plain-bool"],
)
def test_bool_literal_check_rejects_other_annotations(arg_type):
    assert not is_bool_literal(arg_type)


def test_int_literal_keeps_value_option(settings):
    def func(config: IntLiteralConfig):
        assert config.n == 1

    context = RunContext(func, settings=settings, config_cls=IntLiteralConfig)
    options = set(context.argument_parser._option_string_actions)
    assert "--n" in options
    assert "--not-n" not in options

    cordage.run(
        func, ["--n", "1"], config_cls=IntLiteralConfig, config_only=True, settings=settings
    )


@pytest.mark.parametrize(
    ("config_cls", "first_option", "nested_prefix"),
    [
        (RecursiveConfig, "--name", "--child."),
        (RecursiveA, "--b", "--b.a."),
    ],
    ids=["self", "mutual"],
)
def test_recursive_config_not_expanded(settings, config_cls, first_option, nested_prefix, caplog):
    def func(config):
        pass

    with caplog.at_level("WARNING", logger="cordage"):
        context = RunContext(func, settings=settings, config_cls=config_cls)

    assert "Recursive config" in caplog.text
    options = set(context.argument_parser._option_string_actions)
    assert first_option in options
    assert not any(option.startswith(nested_prefix) for option in options)


def test_invalid_cli_value_keeps_argparse_message(settings):
    def func(config: SimpleConfig):
        pass

    with pytest.raises(cordage.exceptions.InvalidValueError, match="invalid int value"):
        cordage.run(func, ["--a", "not-an-int"], settings=settings)


def test_config_only_does_not_add_cordage_options(settings):
    config_only = replace(settings, config_only=True)

    def func(config: SimpleConfig):
        pass

    context = RunContext(func, settings=config_only)
    options = set(context.argument_parser._option_string_actions)

    assert "--trial-index" not in options
    assert "--cordage-comment" not in options
    assert "--output_dir" not in options


def test_config_only_exposes_declared_output_dir(settings):
    @dataclass
    class ConfigWithOutputDir:
        a: int = 1
        output_dir: str = "default"

    config_only = replace(settings, config_only=True)

    def func(config: ConfigWithOutputDir):
        pass

    context = RunContext(func, settings=config_only, config_cls=ConfigWithOutputDir)
    options = set(context.argument_parser._option_string_actions)

    assert "--output_dir" in options
    experiment = context.parse_args(["--output_dir", "custom"])
    assert experiment.manifest.configuration["output_dir"] == "custom"
