"""Unit tests for the config-file/CLI merge.

The merge is exercised directly, without starting a run, so precedence
and reserved-key extraction are pinned independently of config-class
construction.
"""

import json
from dataclasses import replace

import pytest
from config_classes import SimpleConfig

import cordage
from cordage.config_resolution import (
    combine_comments,
    load_config,
    load_configs,
    merge_config,
)


def write_config(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data))
    return path


def test_load_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"alpha": {"a": 1}, "beta": 2}')

    assert load_config(path) == {"alpha": {"a": 1}, "beta": 2}


def test_load_configs_no_files():
    assert load_configs([]) == {}


def test_load_configs_single_file(tmp_path):
    path = write_config(tmp_path, "one.json", {"alpha": {"a": 1}, "beta": 2})

    assert load_configs([path]) == {"alpha": {"a": 1}, "beta": 2}


def test_load_configs_later_file_wins(tmp_path):
    first = write_config(tmp_path, "first.json", {"alpha": 1, "beta": 2})
    second = write_config(tmp_path, "second.json", {"alpha": 3})

    assert load_configs([first, second]) == {"alpha": 3, "beta": 2}
    assert load_configs([second, first]) == {"alpha": 1, "beta": 2}


def test_load_configs_deep_merges_nested_dicts(tmp_path):
    first = write_config(tmp_path, "first.json", {"alpha": {"a": 1, "b": 2}})
    second = write_config(tmp_path, "second.json", {"alpha": {"b": 3, "c": 4}})

    assert load_configs([first, second]) == {"alpha": {"a": 1, "b": 3, "c": 4}}


def test_load_configs_replaces_lists(tmp_path):
    first = write_config(tmp_path, "first.json", {"items": [1, 2], "keep": 1})
    second = write_config(tmp_path, "second.json", {"items": [3]})

    assert load_configs([first, second]) == {"items": [3], "keep": 1}


def test_load_configs_normalizes_dotted_keys_before_merge(tmp_path):
    first = write_config(tmp_path, "first.json", {"alpha.a": 1, "alpha.b": 2})
    second = write_config(tmp_path, "second.json", {"alpha.c": 3})

    assert load_configs([first, second]) == {"alpha": {"a": 1, "b": 2, "c": 3}}


@pytest.mark.parametrize(
    ("cli", "expected"),
    [
        ({}, {}),
        ({"alpha.a": "1"}, {"alpha": {"a": "1"}}),
        ({"alpha.a": "1", "beta": "2"}, {"alpha": {"a": "1"}, "beta": "2"}),
    ],
)
def test_cli_only_is_nested(settings, cli, expected):
    inputs = merge_config(cli, None, settings=settings)

    assert inputs.base_config == expected
    assert inputs.series_spec is None
    assert inputs.trial_indices is None
    assert inputs.output_dir is None
    assert inputs.cli_comment is None
    assert inputs.file_comment is None


def test_file_only(settings):
    file_data = {"alpha": {"a": 1, "b": 2}, "beta": 3}

    inputs = merge_config({}, file_data, settings=settings)

    assert inputs.base_config == file_data


def test_cli_overrides_file_with_deep_merge(settings):
    file_data = {"alpha": {"a": 1, "b": 2}, "beta": 3}
    cli = {"alpha.a": 9, "gamma": 4}

    inputs = merge_config(cli, file_data, settings=settings)

    assert inputs.base_config == {"alpha": {"a": 9, "b": 2}, "beta": 3, "gamma": 4}


def test_inputs_are_not_mutated(settings):
    cli = {"alpha.a": 1, "__series-trial-indices": [2]}
    file_data = {"alpha": {"b": 2}, "__series__": [{"alpha": {"a": 3}}]}

    merge_config(cli, file_data, settings=settings)

    assert cli == {"alpha.a": 1, "__series-trial-indices": [2]}
    assert file_data == {"alpha": {"b": 2}, "__series__": [{"alpha": {"a": 3}}]}


@pytest.mark.parametrize(
    ("file_data", "expected"),
    [
        ({"__series__": [{"alpha": {"a": 1}}]}, [{"alpha": {"a": 1}}]),
        ({"__series__.alpha": [1, 2]}, {"alpha": [1, 2]}),
    ],
)
def test_series_spec_is_extracted(settings, file_data, expected):
    inputs = merge_config({"beta": 3}, file_data, settings=settings)

    assert inputs.series_spec == expected
    assert inputs.base_config == {"beta": 3}


@pytest.mark.parametrize(
    ("cli", "file_data", "expected"),
    [
        ({"__series-trial-indices": [1, 3]}, None, [1, 3]),
        ({}, {"__series-trial-indices": [2, 4]}, [2, 4]),
        ({"__series-trial-indices": [1]}, {"__series-trial-indices": [2]}, [1]),
    ],
)
def test_trial_indices_from_cli_or_file(settings, cli, file_data, expected):
    """CLI currently wins if both sources set the key; a later version
    may reject duplicate sources instead."""
    inputs = merge_config(cli, file_data, settings=settings)

    assert inputs.trial_indices == expected
    assert inputs.base_config == {}


@pytest.mark.parametrize(
    ("file_comment", "cli_comment", "expected"),
    [
        (None, None, ""),
        ("from file", None, "from file"),
        (None, "from cli", "from cli"),
        ("from file", "from cli", "from file\n\nfrom cli"),
    ],
)
def test_combine_comments(file_comment, cli_comment, expected):
    assert combine_comments(file_comment, cli_comment) == expected


def test_comments_are_extracted_from_both_sources(settings):
    cli = {"__cordage-comment__": "from cli", "alpha": 1}
    file_data = {"__cordage-comment__": "from file", "beta": 2}

    inputs = merge_config(cli, file_data, settings=settings)

    assert inputs.cli_comment == "from cli"
    assert inputs.file_comment == "from file"
    assert inputs.base_config == {"alpha": 1, "beta": 2}
    assert combine_comments(inputs.file_comment, inputs.cli_comment) == "from file\n\nfrom cli"


def test_output_dir_is_extracted(settings, tmp_path):
    output_dir = tmp_path / "out"

    inputs = merge_config({"__output-dir__": output_dir, "alpha": 1}, None, settings=settings)

    assert inputs.output_dir == output_dir
    assert inputs.base_config == {"alpha": 1}


def test_config_only_still_extracts_series_keys(settings):
    """In config-only mode Cordage-owned comments are not consumed.
    Other reserved keys are handled as usual.
    """
    config_only_settings = replace(settings, config_only=True)
    file_data = {
        "__series__": {"alpha": [1, 2]},
        "__series-trial-indices": [2],
        "__cordage-comment__": "from file",
    }

    inputs = merge_config({"alpha.b": 3}, file_data, settings=config_only_settings)

    assert inputs.series_spec == {"alpha": [1, 2]}
    assert inputs.trial_indices == [2]
    assert inputs.output_dir is None
    assert inputs.cli_comment is None
    assert inputs.file_comment is None
    assert inputs.base_config == {"alpha": {"b": 3}, "__cordage-comment__": "from file"}


def test_multiple_positional_files_end_to_end(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"a": 1, "b": "from first"})
    second = write_config(tmp_path, "second.json", {"b": "from second"})

    def func(config: SimpleConfig):
        assert config == SimpleConfig(a=1, b="from second")

    cordage.run(func, args=[str(first), str(second)], settings=settings)


def test_cli_overrides_all_config_files(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"a": 1, "b": "from first"})
    second = write_config(tmp_path, "second.json", {"a": 2, "b": "from second"})

    def func(config: SimpleConfig):
        assert config == SimpleConfig(a=9, b="from second")

    cordage.run(func, args=[str(first), str(second), "--a", "9"], settings=settings)
