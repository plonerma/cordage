import json
import math
from dataclasses import replace

import pytest
from config_classes import NestedConfig as Config
from config_classes import SimpleConfig

import cordage
from cordage import Series
from cordage.exceptions import SeriesSpecError
from cordage.series_spec import effective_indices
from cordage.trial_index import match_trial_range, match_trial_range_entry


def test_series_list_creation(settings, resources_path):
    trial_store: list[cordage.Trial] = []

    def func(config: Config, cordage_trial: cordage.Trial, trial_store=trial_store):  # noqa: ARG001
        trial_store.append(cordage_trial)

    config_file = resources_path / "series_list.yml"

    series = cordage.run(func, args=[str(config_file)], settings=settings)

    assert isinstance(series, Series)

    assert series.get_changing_fields() == {("alpha", "a"), ("alpha", "b"), ("beta", "a")}

    for i, t in zip(range(1, 6), trial_store, strict=False):
        assert t.manifest.additional_info["trial_index"] == i
        config = t.manifest.typed_config(Config)
        assert config.alpha.a == i
        assert config.alpha.b == f"b{i}"
        assert config.beta.a == f"c{i}"

        assert t.output_dir == settings.base_output_dir / "experiment" / str(i)


@pytest.mark.parametrize("zero_pad", (True, False))
@pytest.mark.parametrize("letter", "abc")
def test_more_trial_series(settings, resources_path, letter, zero_pad):
    settings = replace(settings, zero_pad_trial_output_dir=zero_pad)

    trial_store: list[cordage.Trial] = []

    def func(config: Config, cordage_trial: cordage.Trial, trial_store=trial_store):  # noqa: ARG001
        trial_store.append(cordage_trial)

    config_file = resources_path / f"series_{letter}.toml"

    cordage.run(
        func,
        args=[str(config_file), "--alpha.b", "b_incorrect"],
        settings=settings,
    )

    base = trial_store[0].manifest.typed_config(Config)
    assert len(trial_store) == base.alphas * base.betas

    for i, trial in enumerate(trial_store, start=1):
        config = trial.manifest.typed_config(Config)
        assert config.alpha.b == "b1"
        assert config.beta.a == "c" + str(math.ceil(i / base.alphas))
        assert config.alpha.a == 1 + ((i - 1) % base.alphas)

        assert trial.manifest.parent_dir is not None
        assert trial.manifest.parent_dir.parts[-1] == "experiment"

        if len(trial_store) < 10 or not zero_pad:
            assert trial.output_dir == settings.base_output_dir / "experiment" / f"{i}"

        else:
            assert trial.output_dir == settings.base_output_dir / "experiment" / f"{i:02}"


def test_invalid_trial_series(settings, resources_path):
    def func(config: Config, cordage_trial: cordage.Trial):
        pass

    config_file = resources_path / "series_invalid.json"

    with pytest.raises(cordage.exceptions.InvalidValueError):
        cordage.run(func, args=[str(config_file)], settings=settings)


@pytest.mark.parametrize(
    "args, expected_trials",
    [
        (("--trial-index", "4-"), (4, 5)),
        (("--trial-index", "2"), (2,)),
        (("--trial-index", "2, 3"), (2, 3)),
        (("--trial-index", "1, 3-5"), (1, 3, 4, 5)),
        (("--trial-index", "-3"), (1, 2, 3)),
    ],
)
def test_partial_series_execution(settings, resources_path, expected_trials, args):
    trial_store: list[cordage.Trial] = []

    def func(config: Config, cordage_trial: cordage.Trial, trial_store=trial_store):  # noqa: ARG001
        trial_store.append(cordage_trial)

    config_file = resources_path / "series_list.yml"

    cordage.run(func, args=[str(config_file), *args], settings=settings)

    assert len(trial_store) == len(expected_trials)

    for i, t in zip(expected_trials, trial_store, strict=False):
        assert t.manifest.additional_info["trial_index"] == i
        config = t.manifest.typed_config(Config)
        assert config.alpha.a == i
        assert config.alpha.b == f"b{i}"
        assert config.beta.a == f"c{i}"

        assert t.output_dir == settings.base_output_dir / "experiment" / str(i)


@pytest.mark.parametrize(
    "text,match",
    [
        ("1-5", (1, 5)),
        (" 1-5", (1, 5)),
        ("1 -5", (1, 5)),
        ("1- 5 ", (1, 5)),
        ("7", 7),
        (" 6", 6),
        ("7 ", 7),
        (" 4 ", 4),
        ("2-78", (2, 78)),
        ("5-", (5, None)),
        ("-8", (None, 8)),
        ("10-20", (10, 20)),
        ("-", False),
        ("-5-8", False),
        ("a-b", False),
        ("3-4-5", False),
        ("", False),
    ],
)
def test_trial_range_entry_matching(text, match):
    if match is False:
        with pytest.raises(ValueError):
            match_trial_range_entry(text)

    else:
        assert match_trial_range_entry(text) == match


@pytest.mark.parametrize(
    "text,match",
    [
        ("1-5, 2-78, -8,7", [(1, 5), (2, 78), (None, 8), 7]),
        ("7, 6, 3", [7, 6, 3]),
        ("10-20, 1, 2, 5-6", [(10, 20), 1, 2, (5, 6)]),
        ("a, a-b, 4", False),
        ("1, 3-4-5, 5, 3", False),
    ],
)
def test_trial_range_matching(text, match):
    if not match:
        with pytest.raises(ValueError):
            match_trial_range(text)

    else:
        assert match_trial_range(text) == match


def test_multiple_overlapping_ranges_are_deduplicated():
    entries = match_trial_range("1-5,3-7")
    assert entries == [(1, 5), (3, 7)]
    assert effective_indices(entries, 10) == [1, 2, 3, 4, 5, 6, 7]


def test_out_of_range_trial_index_raises(settings, resources_path):
    def func(config: Config, cordage_trial: cordage.Trial):
        pass

    config_file = resources_path / "series_simple.yaml"

    with pytest.raises(SeriesSpecError):
        cordage.run(func, args=[str(config_file), "--trial-index", "4"], settings=settings)


def test_trial_index_on_single_trial_run_is_validated(settings):
    """On a single-trial config, index 1 is a no-op and 2 errors."""

    def func(config: SimpleConfig):
        pass

    cordage.run(func, args=["--trial-index", "1"], settings=settings)

    with pytest.raises(SeriesSpecError):
        cordage.run(func, args=["--trial-index", "2"], settings=settings)


def test_non_dict_series_spec_entry_raises_series_spec_error(settings, tmp_path):
    """A list entry that is not a dict must raise SeriesSpecError."""

    def func(config: SimpleConfig):
        pass

    config_file = tmp_path / "series.json"
    config_file.write_text(json.dumps({"a": 1, "__series__": ["not-a-dict"]}))

    with pytest.raises(SeriesSpecError):
        cordage.run(func, args=[str(config_file)], settings=settings)


def test_trial_output_dirs_stable_across_iterations(settings, resources_path):
    def func(config: SimpleConfig, cordage_trial: cordage.Trial):
        pass

    series = cordage.run(
        func, args=[str(resources_path / "series_simple.yaml")], settings=settings
    )

    assert isinstance(series, Series)
    dirs_first = [trial.output_dir for trial in series]
    assert all(d is not None for d in dirs_first)
    assert all(d.parent == series.output_dir for d in dirs_first)

    # iterating again must not reassign the output directories
    dirs_second = [trial.output_dir for trial in series]
    assert dirs_first == dirs_second


@pytest.mark.parametrize(
    ("spec", "expected_calls"),
    [({}, 1), ([], 0), ({"a": []}, 0)],
    ids=["empty-dict", "empty-list", "empty-value-list"],
)
def test_empty_series_specs(settings, tmp_path, spec, expected_calls):
    calls = []

    def func(config: SimpleConfig, trial_store=calls):
        trial_store.append(config.a)

    config_file = tmp_path / "series.json"
    config_file.write_text(json.dumps({"a": 1, "__series__": spec}))

    series = cordage.run(func, args=[str(config_file)], settings=settings)

    assert isinstance(series, Series)
    assert len(calls) == expected_calls
    assert len(series.trials) == expected_calls
