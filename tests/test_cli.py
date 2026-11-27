import logging
from dataclasses import dataclass

import pytest
from config_classes import LongConfig, SimpleConfig

import cordage

log = logging.getLogger(__name__)


def test_manual_output_dir(global_config, tmp_path):
    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(
        func,
        args=["--output_dir", str(tmp_path / "some_specific_output_dir")],
        global_config=global_config,
    )

    assert experiment.output_dir == tmp_path / "some_specific_output_dir"


def test_manual_output_dir_for_series(global_config, tmp_path, resources_path):
    def func(config: SimpleConfig, cordage_trial, output_dir):  # noqa: ARG001
        assert "trial_index" in cordage_trial.metadata.additional_info
        assert output_dir == tmp_path / "some_specific_output_dir" / str(
            cordage_trial.metadata.additional_info["trial_index"]
        )

    cordage.run(
        func,
        args=[
            "--output_dir",
            str(tmp_path / "some_specific_output_dir"),
            str(resources_path / "series_simple.yaml"),
        ],
        global_config=global_config,
    )


def test_help(capfd, global_config):
    def func(config: LongConfig):  # noqa: ARG001
        """short_function_description

        long_description

        :param config: Configuration to use.
        """
        msg = "This should not be executed."
        raise RuntimeError(msg)

    with pytest.raises(SystemExit):
        cordage.run(func, args=["--help"], global_config=global_config)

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

    assert "[config_file]" in first_line
    assert "<configuration options to overwrite>" in first_line


def test_explicit_description(capfd, global_config):
    def func(config: LongConfig):  # noqa: ARG001
        msg = "This should not be executed."
        raise RuntimeError(msg)

    with pytest.raises(SystemExit):
        cordage.run(
            func, args=["--help"], global_config=global_config, description="EXPLICIT_DESCRIPTION"
        )

    out, _ = capfd.readouterr()

    assert "EXPLICIT_DESCRIPTION" in out


def test_unresolvable_annotation_is_excluded_from_cli(global_config):
    """Unresolvable annotations are skipped, not fatal."""

    @dataclass
    class BrokenConfig:
        a: int = 1
        broken: "DoesNotExist" = "x"  # noqa: F821  # ty: ignore[unresolved-reference]

    def func(config: BrokenConfig):
        raise NotImplementedError

    context = cordage.FunctionContext(func, global_config=global_config)

    help_text = context.argument_parser.format_help()
    assert "--a" in help_text
    assert "--broken" not in help_text
