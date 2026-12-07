"""Unresolvable annotations are reported instead of dropped silently.

Quoted annotations naming a local alias cannot be resolved from module
globals; that is the partial-resolution path in the type resolver.
"""

import dataclasses
from dataclasses import InitVar, dataclass
from pathlib import Path

import pytest

import cordage
from cordage.config_resolution import resolve_defaults_with_provenance
from cordage.runner import RunContext


def test_cli_warning_includes_cause(settings, caplog):
    local_type = int

    @dataclass
    class Config:
        value: "local_type" = 1

    def run(config: Config):
        pass

    # The parser is where the CLI reports the failure. Running the
    # function cannot succeed with an unresolved field annotation.
    with caplog.at_level("WARNING", logger="cordage"):
        RunContext(run, settings=settings)

    assert "cannot resolve annotation" in caplog.text
    assert "value" in caplog.text
    assert "local_type" in caplog.text


def test_defaults_warn_and_keep_unresolved_initvar(caplog):
    local_type = int

    @dataclass
    class Config:
        init_value: "InitVar[local_type]" = 7
        value: int = 1

    with caplog.at_level("WARNING", logger="cordage"):
        defaults, origins = resolve_defaults_with_provenance(Config, {})

    assert "cannot resolve annotation at init_value" in caplog.text
    assert ("init_value",) in defaults
    assert ("init_value",) in origins


def test_defaults_warn_with_nested_dotted_path(caplog):
    local_type = int

    @dataclass
    class Inner:
        value: "local_type" = 1

    @dataclass
    class Outer:
        inner: Inner = dataclasses.field(default_factory=Inner)

    with caplog.at_level("WARNING", logger="cordage"):
        resolve_defaults_with_provenance(Outer, {})

    assert "cannot resolve annotation at inner.value" in caplog.text


def test_unresolved_config_param_raises_with_cause(settings):
    @dataclass
    class HiddenConfig:
        value: int = 1

    def run(config: "HiddenConfig"):
        pass

    with pytest.raises(TypeError, match="config") as exc_info:
        cordage.run(run, args=[], config_only=True, settings=settings)

    assert "HiddenConfig" in str(exc_info.value)
    assert "not defined" in str(exc_info.value)


def test_unresolved_output_dir_param_raises(settings):
    str_alias = str

    @dataclass
    class Config:
        value: int = 1

    def run(config: Config, output_dir: "str_alias"):
        pass

    with pytest.raises(TypeError, match="output_dir"):
        cordage.run(run, args=[], settings=settings)


def test_unresolved_output_dir_field_raises(settings):
    path_alias = Path

    @dataclass
    class Config:
        value: int = 1
        output_dir: "path_alias" = Path(".")

    def run(config: Config):
        pass

    with pytest.raises(TypeError, match="output_dir"):
        cordage.run(run, args=[], settings=settings)
