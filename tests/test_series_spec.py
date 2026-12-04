"""Tests for cordage.series_spec.

The spec domain is small enough to enumerate exhaustively: keys from
{"a", "b"}, leaves from {[1], [1, 2], [1, 2, 3]}, depth <= 2. This
covers every interesting shape (flat, nested, mixed).
"""

from itertools import combinations, product

import pytest

from cordage import series_spec
from cordage.exceptions import SeriesSpecError
from cordage.utils.nested import flattened_items

_LEAVES = [[1], [1, 2], [1, 2, 3]]
_KEYS = ("a", "b")


def _sub_specs(depth):
    """All dict specs over keys {'a', 'b'} of at most `depth` levels."""
    for n_keys in range(1, len(_KEYS) + 1):
        for key_subset in combinations(_KEYS, n_keys):
            value_options = [list(_LEAVES)]
            if depth > 1:
                value_options.append(list(_sub_specs(depth - 1)))
            options = value_options[0] + (value_options[1] if depth > 1 else [])
            for combo in product(options, repeat=n_keys):
                yield dict(zip(key_subset, combo, strict=True))


ALL_SPECS = list(_sub_specs(2))


def leaf_lengths(spec):
    if isinstance(spec, dict):
        for value in spec.values():
            yield from leaf_lengths(value)
    else:
        yield len(spec)


def test_num_trials_equals_product_of_leaf_lengths():
    for spec in ALL_SPECS:
        expected = 1
        for n in leaf_lengths(spec):
            expected *= n
        assert series_spec.num_trials(spec) == expected


def test_iter_trial_updates_yields_num_trials_updates():
    for spec in ALL_SPECS:
        updates = list(series_spec.iter_trial_updates(spec))
        assert len(updates) == series_spec.num_trials(spec)
        assert all(isinstance(u, dict) for u in updates)


def test_iter_trial_updates_empty_specs():
    assert list(series_spec.iter_trial_updates({})) == [{}]
    assert list(series_spec.iter_trial_updates({"a": []})) == []
    assert list(series_spec.iter_trial_updates([])) == []


def test_changing_fields_matches_flattened_keys():
    for spec in ALL_SPECS:
        expected = {k for k, _ in flattened_items(spec, sep=".")}
        assert series_spec.changing_fields(spec, sep=".") == expected


def test_changing_fields_dict_spec():
    spec = {"alpha": {"a": [1, 2], "b": [3]}, "beta": [4]}
    assert series_spec.changing_fields(spec) == {("alpha", "a"), ("alpha", "b"), ("beta",)}
    assert series_spec.changing_fields(spec, sep=".") == {"alpha.a", "alpha.b", "beta"}


def test_changing_fields_list_spec():
    spec = [{"a": 1, "b.c": 2}, {"a": 2, "d": 3}]
    assert series_spec.changing_fields(spec) == {("a",), ("b.c",), ("d",)}
    assert series_spec.changing_fields(spec, sep=".") == {"a", "b.c", "d"}


def test_changing_fields_none_spec():
    assert series_spec.changing_fields(None) == set()


def test_validate_series_spec_accepts_valid_specs():
    series_spec.validate_series_spec(None)
    series_spec.validate_series_spec([{"a": 1}, {"b": 2}])
    series_spec.validate_series_spec({"a": [1, 2], "b": {"c": [3]}})


def test_validate_series_spec_rejects_non_list_leaf():
    with pytest.raises(SeriesSpecError):
        series_spec.validate_series_spec({"a": [1], "b": {"c": "not-a-list"}})


def test_validate_series_spec_rejects_deeply_nested_non_list_leaf():
    with pytest.raises(SeriesSpecError):
        series_spec.validate_series_spec({"a": {"b": {"c": 1}}})


def test_validate_series_spec_rejects_non_dict_list_entry():
    with pytest.raises(SeriesSpecError):
        series_spec.validate_series_spec([{"a": 1}, "not-a-dict"])


def test_validate_series_spec_rejects_scalar_spec():
    with pytest.raises(SeriesSpecError):
        series_spec.validate_series_spec(42)


def test_validate_series_config():
    series_spec.validate_series_config({})
    series_spec.validate_series_config({"series_skip": 2})
    series_spec.validate_series_config({"series_trial": 2})
    with pytest.raises(SeriesSpecError):
        series_spec.validate_series_config({"series_skip": 2, "series_trial": 3})


def test_normalize_series_spec_nests_dotted_keys():
    assert series_spec.normalize_series_spec([{"a.b": 1, "c": 2}]) == [{"a": {"b": 1}, "c": 2}]
    assert series_spec.normalize_series_spec({"a.b": [1, 2]}) == {"a.b": [1, 2]}
    assert series_spec.normalize_series_spec(None) is None


def test_normalized_series_spec_owns_its_leaves():
    source = [{"a": [1]}]
    normalized = series_spec.normalize_series_spec(source)
    assert isinstance(normalized, list)
    normalized[0]["a"].append(2)
    assert source == [{"a": [1]}]


def test_trial_updates_own_their_leaves():
    spec = {"a": [[1], [2]]}
    updates = list(series_spec.iter_trial_updates(spec))
    updates[0]["a"].append(3)
    assert spec == {"a": [[1], [2]]}
    assert updates[1] == {"a": [2]}


def test_effective_indices_all():
    assert series_spec.effective_indices(None, 3) == [1, 2, 3]
    assert series_spec.effective_indices([], 3) == [1, 2, 3]


def test_effective_indices_single_and_ranges():
    assert series_spec.effective_indices([2, (1, 2)], 5) == [2, 1]
    assert series_spec.effective_indices([(None, 2)], 5) == [1, 2]
    assert series_spec.effective_indices([(3, None)], 5) == [3, 4, 5]
    assert series_spec.effective_indices([(2, None)], 3) == [2, 3]


def test_effective_indices_dedupes():
    assert series_spec.effective_indices([1, (1, 2), 2], 5) == [1, 2]


@pytest.mark.parametrize(
    "indices",
    [[100], [(50, 100)], [(2, 100)]],
    ids=["index", "range", "open-ended-range"],
)
def test_effective_indices_rejects_out_of_range(indices):
    with pytest.raises(SeriesSpecError):
        series_spec.effective_indices(indices, 3)


def _entry_options(total):
    """All valid single entries for a series of `total` trials."""
    options: list = list(range(1, total + 1))
    for start in [None, *range(1, total + 1)]:
        for end in [None, *range(1, total + 1)]:
            if start is not None and end is not None and start > end:
                continue
            options.append((start, end))
    return options


def test_effective_indices_properties():
    for total in (1, 2, 3):
        options = _entry_options(total)
        for length in range(0, 3):
            for combo in product(options, repeat=length):
                result = series_spec.effective_indices(list(combo), total)
                # no duplicates
                assert len(result) == len(set(result))
                # all in range
                assert all(1 <= i <= total for i in result)


def test_iter_trial_updates_dict_spec_cartesian():
    spec = {"a": [1, 2], "b": ["x", "y", "z"]}
    updates = list(series_spec.iter_trial_updates(spec))
    assert len(updates) == 6
    assert {(u["a"], u["b"]) for u in updates} == set(product([1, 2], ["x", "y", "z"]))


def test_validate_trial_indices_ok():
    series_spec.validate_trial_indices(None, 3)
    series_spec.validate_trial_indices([], 3)
    series_spec.validate_trial_indices([1, (1, 3), (None, 2), (2, None)], 3)


def test_validate_trial_indices_rejects_out_of_range_int():
    with pytest.raises(SeriesSpecError):
        series_spec.validate_trial_indices([4], 3)


def test_validate_trial_indices_rejects_zero_and_negative():
    with pytest.raises(SeriesSpecError):
        series_spec.validate_trial_indices([0], 3)
    with pytest.raises(SeriesSpecError):
        series_spec.validate_trial_indices([-1], 3)


def test_validate_trial_indices_rejects_out_of_range_bound():
    with pytest.raises(SeriesSpecError):
        series_spec.validate_trial_indices([(1, 10)], 3)
    with pytest.raises(SeriesSpecError):
        series_spec.validate_trial_indices([(0, 2)], 3)


def test_validate_trial_indices_rejects_reversed_range():
    with pytest.raises(SeriesSpecError):
        series_spec.validate_trial_indices([(3, 1)], 5)
