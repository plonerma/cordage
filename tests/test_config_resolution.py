"""Unit tests for the config-file/CLI merge.

The merge is exercised directly, without starting a run, so precedence
and reserved-key extraction are pinned independently of config-class
construction.
"""

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from config_classes import SimpleConfig

import cordage
from cordage.config_resolution import (
    ConfigSource,
    join_comments,
    load_config,
    load_config_sources,
    merge_config_sources,
)
from cordage.utils.provenance import Origin, ProvenanceNode


def write_config(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data))
    return path


def loaded(paths, settings):
    config_only = replace(settings, config_only=True)
    sources = load_config_sources(paths, settings=config_only)
    return merge_config_sources(sources, settings=config_only).base_config


def origins_for(paths, settings):
    sources = load_config_sources(paths, settings=settings)
    return merge_config_sources(sources, settings=settings).origins


def inputs_for(cli, file_data, settings):
    sources = []
    if file_data is not None:
        sources.append(
            ConfigSource.from_data(
                file_data, Origin(kind="file", source=Path("file.json")), settings=settings
            )
        )
    sources.append(ConfigSource.from_data(cli, Origin(kind="cli"), settings=settings))
    return merge_config_sources(sources, settings=settings)


def test_load_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"alpha": {"a": 1}, "beta": 2}')

    assert load_config(path) == {"alpha": {"a": 1}, "beta": 2}


def test_load_configs_no_files(settings):
    assert loaded([], settings=settings) == {}


def test_load_configs_single_file(settings, tmp_path):
    path = write_config(tmp_path, "one.json", {"alpha": {"a": 1}, "beta": 2})

    assert loaded([path], settings=settings) == {"alpha": {"a": 1}, "beta": 2}


def test_load_configs_later_file_wins(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"alpha": 1, "beta": 2})
    second = write_config(tmp_path, "second.json", {"alpha": 3})

    assert loaded([first, second], settings=settings) == {"alpha": 3, "beta": 2}
    assert loaded([second, first], settings=settings) == {"alpha": 1, "beta": 2}


def test_load_configs_deep_merges_nested_dicts(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"alpha": {"a": 1, "b": 2}})
    second = write_config(tmp_path, "second.json", {"alpha": {"b": 3, "c": 4}})

    assert loaded([first, second], settings=settings) == {"alpha": {"a": 1, "b": 3, "c": 4}}


def test_load_configs_replaces_lists(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"items": [1, 2], "keep": 1})
    second = write_config(tmp_path, "second.json", {"items": [3]})

    assert loaded([first, second], settings=settings) == {"items": [3], "keep": 1}


def test_load_configs_normalizes_dotted_keys_before_merge(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"alpha.a": 1, "alpha.b": 2})
    second = write_config(tmp_path, "second.json", {"alpha.c": 3})

    assert loaded([first, second], settings=settings) == {"alpha": {"a": 1, "b": 2, "c": 3}}


@pytest.mark.parametrize(
    "key",
    ["__series__", "output_dir", "__cordage-comment__", "__series-trial-indices"],
)
def test_duplicate_reserved_key_across_files_raises(settings, tmp_path, key):
    first = write_config(tmp_path, "first.json", {key: 1})
    second = write_config(tmp_path, "second.json", {key: 2})

    with pytest.raises(cordage.exceptions.ConfigConflictError) as exc:
        loaded([first, second], settings=settings)

    assert key in str(exc.value)
    assert "may appear in only one config file" in str(exc.value)
    assert "first.json" in str(exc.value)
    assert "second.json" in str(exc.value)


def test_dotted_reserved_key_counts_as_duplicate(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"__series__.alpha": [1]})
    second = write_config(tmp_path, "second.json", {"__series__": {"beta": [2]}})

    with pytest.raises(cordage.exceptions.ConfigConflictError) as exc:
        loaded([first, second], settings=settings)

    assert "__series__" in str(exc.value)


def test_reserved_key_in_single_file_is_allowed(settings, tmp_path):
    path = write_config(tmp_path, "config.json", {"__series__": {"alpha": [1]}, "beta": 2})

    assert loaded([path], settings=settings) == {"__series__": {"alpha": [1]}, "beta": 2}


def test_duplicate_reserved_key_in_same_file_raises(settings, tmp_path):
    path = write_config(tmp_path, "config.json", {"__series__": {"a": 1}, "__series__.b": 2})

    with pytest.raises(cordage.exceptions.ConfigConflictError) as exc:
        loaded([path], settings=settings)

    assert "may appear only once in a config file" in str(exc.value)
    assert "config.json" in str(exc.value)


def test_nested_reserved_key_is_not_top_level(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"alpha": {"__series__": 1}})
    second = write_config(tmp_path, "second.json", {"alpha": {"__series__": 2}})

    assert loaded([first, second], settings=settings) == {"alpha": {"__series__": 2}}


def test_reserved_keys_follow_settings(settings, tmp_path):
    custom = replace(settings, _series_spec_key="__grid__")
    first = write_config(tmp_path, "first.json", {"__grid__": 1})
    second = write_config(tmp_path, "second.json", {"__grid__": 2})

    with pytest.raises(cordage.exceptions.ConfigConflictError) as exc:
        loaded([first, second], settings=custom)

    assert "__grid__" in str(exc.value)


def test_duplicate_reserved_key_end_to_end(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"__cordage-comment__": "one"})
    second = write_config(tmp_path, "second.json", {"__cordage-comment__": "two"})

    def func(config: SimpleConfig):
        pass

    with pytest.raises(cordage.exceptions.ConfigConflictError):
        cordage.run(func, args=[str(first), str(second)], settings=settings)


@pytest.mark.parametrize(
    ("cli", "expected"),
    [
        ({}, {}),
        ({"alpha.a": "1"}, {"alpha": {"a": "1"}}),
        ({"alpha.a": "1", "beta": "2"}, {"alpha": {"a": "1"}, "beta": "2"}),
    ],
)
def test_cli_only_is_nested(settings, cli, expected):
    inputs = inputs_for(cli, None, settings=settings)

    assert inputs.base_config == expected
    assert inputs.series_spec is None
    assert inputs.trial_indices is None
    assert inputs.output_dir is None
    assert inputs.comment == ""


def test_file_only(settings):
    file_data = {"alpha": {"a": 1, "b": 2}, "beta": 3}

    inputs = inputs_for({}, file_data, settings=settings)

    assert inputs.base_config == file_data


def test_cli_overrides_file_with_deep_merge(settings):
    file_data = {"alpha": {"a": 1, "b": 2}, "beta": 3}
    cli = {"alpha.a": 9, "gamma": 4}

    inputs = inputs_for(cli, file_data, settings=settings)

    assert inputs.base_config == {"alpha": {"a": 9, "b": 2}, "beta": 3, "gamma": 4}


def test_inputs_are_not_mutated(settings):
    cli = {"alpha.a": 1, "__series-trial-indices": [2]}
    file_data = {"alpha": {"b": 2}, "__series__": [{"alpha": {"a": 3}}]}

    inputs_for(cli, file_data, settings=settings)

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
    inputs = inputs_for({"beta": 3}, file_data, settings=settings)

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
    inputs = inputs_for(cli, file_data, settings=settings)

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
def test_join_comments(file_comment, cli_comment, expected):
    assert join_comments([file_comment, cli_comment]) == expected


def test_comments_are_extracted_from_both_sources(settings):
    cli = {"__cordage-comment__": "from cli", "alpha": 1}
    file_data = {"__cordage-comment__": "from file", "beta": 2}

    inputs = inputs_for(cli, file_data, settings=settings)

    assert inputs.comment == "from file\n\nfrom cli"
    assert inputs.base_config == {"alpha": 1, "beta": 2}


def test_output_dir_is_extracted(settings, tmp_path):
    output_dir = tmp_path / "out"

    inputs = inputs_for({"output_dir": output_dir, "alpha": 1}, None, settings=settings)

    assert inputs.output_dir == output_dir
    assert inputs.base_config == {"alpha": 1}


def test_config_file_output_dir_is_used(settings, tmp_path):
    chosen = tmp_path / "chosen"
    path = write_config(tmp_path, "config.json", {"output_dir": str(chosen)})

    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(func, args=[str(path)], settings=settings)

    assert experiment.output_dir == chosen
    entry = experiment.manifest.provenance[("output_dir",)]
    assert entry.origins == (Origin(kind="file", source=path),)


def test_cli_output_dir_overrides_config_file(settings, tmp_path):
    path = write_config(tmp_path, "config.json", {"output_dir": str(tmp_path / "from_file")})
    chosen = tmp_path / "from_cli"

    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(
        func, args=[str(path), "--output_dir", str(chosen)], settings=settings
    )

    assert experiment.output_dir == chosen
    entry = experiment.manifest.provenance[("output_dir",)]
    assert [origin.kind for origin in entry.origins] == ["file", "cli"]
    assert entry.last_origin.kind == "cli"


def test_config_only_ignores_reserved_keys(settings):
    """In config-only mode Cordage does not know reserved keys."""
    config_only_settings = replace(settings, config_only=True)
    file_data = {
        "__series__": {"alpha": [1, 2]},
        "__series-trial-indices": [2],
        "__cordage-comment__": "from file",
    }

    inputs = inputs_for({"alpha.b": 3}, file_data, settings=config_only_settings)

    assert inputs.series_spec is None
    assert inputs.trial_indices is None
    assert inputs.output_dir is None
    assert inputs.comment == ""
    assert inputs.base_config == {
        "alpha": {"b": 3},
        "__series__": {"alpha": [1, 2]},
        "__series-trial-indices": [2],
        "__cordage-comment__": "from file",
    }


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


def paths(origins: ProvenanceNode) -> set[tuple[Any, ...]]:
    """Explicit paths in a provenance tree, excluding the root."""
    return {tuple(path) for path, _ in origins.walk() if path}


def test_provenance_tree_assigns_with_ignore():
    origins = ProvenanceNode.mapping()
    first = Origin(kind="file", source=Path("a.json"))
    second = Origin(kind="cli")

    origins.record_source(("alpha",), 1, first)
    origins.record_source(("alpha",), 2, second)
    origins.record_source(("beta",), 3, second)
    origins.record_source(("gamma",), 4, second, ignore=["gamma"])

    assert origins[("alpha",)].origins == (first, second)
    assert origins[("beta",)].origins == (second,)
    assert ("gamma",) not in paths(origins)


def test_provenance_tree_prunes_replaced_subtree():
    origins = ProvenanceNode.mapping()
    file_origin = Origin(kind="file", source=Path("a.json"))
    origins.record_source(("training",), {"lr": 1, "batch_size": 32}, file_origin)

    origins.record_source(("training",), "scalar", Origin(kind="cli"))

    assert paths(origins) == {("training",)}
    assert origins[("training",)].origins == (Origin(kind="cli"),)

    origins.record_source(("training",), {"lr": 1}, file_origin)

    assert paths(origins) == {("training",), ("training", "lr")}
    assert origins[("training", "lr")].origins == (file_origin,)


def test_overlaps_summary_limits_examples():
    origins = ProvenanceNode.mapping()

    assert origins.overlaps_summary() == ""

    for i in range(12):
        name = f"field{i}"
        origins.record_source((name,), 1, Origin(kind="file", source=Path(f"{i}.json")))
        origins.record_source((name,), 2, Origin(kind="cli"))

    summary = origins.overlaps_summary(limit=3)

    assert "'field0'" in summary
    assert "'field2'" in summary
    assert "'field3'" not in summary
    assert "and 9 more" in summary


def test_file_origins_are_granular(settings, tmp_path):
    path = write_config(tmp_path, "config.json", {"alpha": {"a": 1}, "beta": 2})

    origins = origins_for([path], settings=settings)

    assert paths(origins) == {("alpha", "a"), ("beta",)}
    assert origins[("alpha", "a")].origins == (Origin(kind="file", source=path),)
    assert not origins[("alpha", "a")].has_multiple_origins


def test_nested_provenance_is_granular(settings, tmp_path):
    first = write_config(
        tmp_path,
        "first.json",
        {"training": {"max_grad": 1.0, "batch_size": 32}},
    )
    second = write_config(tmp_path, "second.json", {"training": {"lr": 0.01}})

    origins = origins_for([first, second], settings=settings)

    expected = {("training", "max_grad"), ("training", "batch_size"), ("training", "lr")}
    assert paths(origins) == expected
    assert origins[("training", "max_grad")].last_origin == Origin(kind="file", source=first)
    assert origins[("training", "batch_size")].last_origin == Origin(kind="file", source=first)
    assert origins[("training", "lr")].last_origin == Origin(kind="file", source=second)
    assert all(not node.has_multiple_origins for _, node in origins.walk())


def test_multiple_files_record_each_source(settings, tmp_path):
    first = write_config(tmp_path, "a.json", {"alpha": 1, "beta": 1})
    second = write_config(tmp_path, "b.json", {"alpha": 2, "gamma": 2})

    origins = origins_for([first, second], settings=settings)

    assert paths(origins) == {("alpha",), ("beta",), ("gamma",)}
    assert origins[("alpha",)].origins == (
        Origin(kind="file", source=first),
        Origin(kind="file", source=second),
    )
    assert origins[("alpha",)].last_origin.source == second
    assert origins[("alpha",)].has_multiple_origins
    assert not origins[("beta",)].has_multiple_origins


def test_cli_value_appends_origin(settings, tmp_path):
    path = write_config(tmp_path, "config.json", {"alpha": {"a": 1}, "beta": 2})
    sources = load_config_sources([path], settings=settings)
    sources.append(
        ConfigSource.from_data({"alpha.a": 3, "gamma": 4}, Origin(kind="cli"), settings=settings)
    )
    inputs = merge_config_sources(sources, settings=settings)

    assert inputs.origins[("alpha", "a")].origins == (
        Origin(kind="file", source=path),
        Origin(kind="cli"),
    )
    assert inputs.origins[("alpha", "a")].has_multiple_origins
    assert inputs.origins[("gamma",)].origins == (Origin(kind="cli"),)
    assert not inputs.origins[("gamma",)].has_multiple_origins


def test_reserved_keys_have_no_provenance(settings, tmp_path):
    path = write_config(
        tmp_path,
        "config.json",
        {
            "__series__": {"alpha": [1]},
            "__cordage-comment__": "a comment",
            "__series-trial-indices": [1],
            "beta": 2,
        },
    )

    origins = origins_for([path], settings=settings)

    assert paths(origins) == {("beta",)}


def test_cli_reserved_keys_have_no_provenance(settings):
    inputs = inputs_for({"__series-trial-indices": [1], "alpha": 1}, None, settings=settings)

    assert paths(inputs.origins) == {("alpha",)}


def test_overlap_error_raises_during_experiment_build(settings, tmp_path):
    error_settings = replace(settings, overlap_error=True)
    path = write_config(tmp_path, "config.json", {"a": 1})

    def func(config: SimpleConfig):
        pass

    with pytest.raises(cordage.exceptions.ConfigConflictError) as exc:
        cordage.run(func, args=[str(path), "--a", "2"], settings=error_settings)

    assert "Config fields set by more than one source" in str(exc.value)
    assert "'a'" in str(exc.value)
    assert "winner cli" in str(exc.value)


def test_overlap_warning_is_written_to_run_log(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"a": 1, "b": "first"})
    second = write_config(tmp_path, "second.json", {"a": 2})

    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(func, args=[str(first), str(second)], settings=settings)
    log_text = (experiment.output_dir / settings.logging_filename).read_text()

    assert "Config fields set by more than one source" in log_text
    assert "'a'" in log_text
    assert "winner" in log_text


def test_provenance_is_written_to_manifest(settings, tmp_path):
    path = write_config(tmp_path, "config.json", {"a": 1})

    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(func, args=[str(path)], settings=settings)
    data = json.loads((experiment.output_dir / "cordage.json").read_text())

    file_origin = data["provenance"]["children"]["a"]["origins"][0]
    assert file_origin["kind"] == "file"
    assert Path(file_origin["source"]) == path
    assert data["provenance"]["children"]["b"]["default"]["captured"] == "test"


def test_series_origin_wins_over_cli(settings, tmp_path):
    path = write_config(tmp_path, "series.json", {"a": 1, "__series__": {"a": [2]}})

    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(func, args=[str(path), "--a", "9"], settings=settings)
    assert isinstance(experiment, cordage.Series)
    trial = experiment.trials[0]
    entry = trial.manifest.provenance[("a",)]

    assert [origin.kind for origin in entry.origins] == ["file", "cli", "series"]
    assert entry.last_origin.kind == "series"
    assert trial.manifest.typed_config(SimpleConfig).a == 2


def test_generated_origin_is_added_once(settings):
    @dataclass
    class OutputDirConfig:
        output_dir: Path = Path(".")

    def func(config: OutputDirConfig):
        pass

    experiment = cordage.run(func, args=[], settings=settings)
    assert isinstance(experiment, cordage.Trial)
    entry = experiment.manifest.provenance[("output_dir",)]

    assert entry.last_origin.kind == "generated"
    assert sum(origin.kind == "generated" for origin in entry.origins) == 1

    _ = experiment.manifest.typed_config(OutputDirConfig)
    assert sum(origin.kind == "generated" for origin in entry.origins) == 1


def test_series_override_is_not_an_overlap_error(settings, tmp_path):
    error_settings = replace(settings, overlap_error=True)
    path = write_config(tmp_path, "series.json", {"a": 1, "__series__": {"a": [2]}})

    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(func, args=[str(path)], settings=error_settings)
    assert isinstance(experiment, cordage.Series)
    assert experiment.trials[0].manifest.provenance[("a",)].last_origin.kind == "series"


def test_series_overwrite_from_file_logs_info(settings, tmp_path):
    path = write_config(tmp_path, "series.json", {"a": 1, "__series__": {"a": [2]}})

    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(func, args=[str(path)], settings=settings)
    assert isinstance(experiment, cordage.Series)
    log_text = (experiment.trials[0].output_dir / settings.logging_filename).read_text()

    assert "Field 'a' from file:" in log_text
    assert "overwritten by the trial config" in log_text


def test_series_overwrite_from_cli_logs_warning(settings, tmp_path):
    path = write_config(tmp_path, "series.json", {"a": 1, "__series__": {"a": [2]}})

    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(func, args=[str(path), "--a", "3"], settings=settings)
    assert isinstance(experiment, cordage.Series)
    log_text = (experiment.trials[0].output_dir / settings.logging_filename).read_text()

    assert "Field 'a' from cli is overwritten by the trial config." in log_text


def test_output_dir_overlap_error_is_raised_during_merge(settings, tmp_path):
    error_settings = replace(settings, overlap_error=True)
    path = write_config(tmp_path, "config.json", {"output_dir": str(tmp_path / "from_file")})

    def func(config: SimpleConfig):
        pass

    with pytest.raises(cordage.exceptions.ConfigConflictError):
        cordage.run(
            func,
            args=[str(path), "--output_dir", str(tmp_path / "from_cli")],
            settings=error_settings,
        )


def test_series_warns_once_for_all_trials(settings, tmp_path):
    first = write_config(tmp_path, "first.json", {"a": 1, "b": "first"})
    second = write_config(tmp_path, "second.json", {"a": 2})
    series_file = write_config(tmp_path, "series.json", {"__series__": {"b": ["x", "y"]}})

    def func(config: SimpleConfig):
        pass

    experiment = cordage.run(
        func, args=[str(first), str(second), str(series_file)], settings=settings
    )
    assert isinstance(experiment, cordage.Series)
    marker = "Config fields set by more than one source"
    series_log = (experiment.output_dir / settings.logging_filename).read_text()

    assert series_log.count(marker) == 1
    for trial in experiment.trials:
        trial_log = (trial.output_dir / settings.logging_filename).read_text()
        assert marker not in trial_log


def test_join_does_not_mutate_source_data(settings):
    source = ConfigSource.from_data({"alpha": 1}, Origin(kind="cli"), settings=settings)
    before = source.config.copy()

    merge_config_sources([source], settings=settings)

    assert source.config == before
