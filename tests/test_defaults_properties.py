"""Property-style checks of the resolved defaults against dacite.

Cases are generated deterministically from a pool of field recipes: each
recipe covers a branch of the spec walk, and each test enumerates which
fields are supplied and with which values. Failures are reproducible
from the recipe name and the generated ``given`` dict printed by pytest.
"""

import itertools
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import InitVar, dataclass, field, make_dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, NamedTuple, Union

import pytest

from cordage.config_resolution import resolve_defaults_with_provenance
from cordage.utils.config_updates import apply_default_updates
from cordage.utils.plain_value_conversion import from_dict
from cordage.utils.provenance import UNCAPTURED, ProvenanceNode

OMIT = object()


@dataclass
class Inner:
    x: int = 1
    label: str = "inner"


class Recipe(NamedTuple):
    name: str
    annotation: Any
    default: Any
    values: tuple[Any, ...] = ()


# One recipe per branch of defaults.py. A union whose first branch is a
# scalar is covered separately: its default is uncapturable, so no
# leaves are recorded for it.
RECIPES: tuple[Recipe, ...] = (
    Recipe("count", int, 1, (0, 7)),
    Recipe("title", str, "default", ("given",)),
    Recipe("flag", bool, False, (True,)),
    Recipe("path", Path, Path("."), (Path("data"),)),
    Recipe("items", list[int], field(default_factory=list), ([1, 2],)),
    Recipe("labels", dict[str, int], field(default_factory=dict), ({"a": 1},)),
    Recipe("unique", set[int], field(default_factory=set), ({1, 2},)),
    Recipe("frozen", frozenset[str], field(default_factory=frozenset), (frozenset({"a"}),)),
    Recipe("pair", tuple[int, ...], field(default_factory=tuple), ((1, 2),)),
    Recipe("inner", Inner, field(default_factory=Inner), (Inner(x=3), {"x": 3}, {"label": "z"})),
    Recipe("maybe", Inner | None, field(default_factory=Inner), (None, {"x": 4})),
    Recipe("legacy", Union[Inner, str], field(default_factory=Inner), ("text", {"x": 2})),  # noqa: UP007
    Recipe("tagged", Annotated[int, "meta"], 5, (9,)),
    Recipe("as_string", "int", 4, (8,)),
    Recipe("scale", InitVar[float], 2.0, (3.5,)),
    Recipe("fixed", int, field(init=False, default=42), (99,)),
    Recipe("opaque", Inner, field(default_factory=lambda: Inner(x=9)), (Inner(x=5),)),
    Recipe("mapping", Inner, field(default=MappingProxyType({"x": 2})), ({"x": 8},)),
    Recipe("items_of_inner", list[Inner], field(default_factory=list), ([{"x": 4}],)),
    Recipe("keyed", dict[str, Inner], field(default_factory=dict), ({"k": {"x": 3}},)),
)


def _given_paths(value: Any, prefix: tuple[str | int, ...] = ()) -> set[tuple[str | int, ...]]:
    """Flatten the paths a given mapping or sequence already fills."""
    paths: set[tuple[str | int, ...]] = set()
    if isinstance(value, Mapping):
        for key, item in value.items():
            path = (*prefix, key)
            paths.add(path)
            paths.update(_given_paths(item, path))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            path = (*prefix, index)
            paths.add(path)
            paths.update(_given_paths(item, path))
    return paths


def _assert_resolved_matches_dacite(config_cls: type[Any], given: dict[str, Any]) -> None:
    """Check the resolved defaults build the same config as dacite."""
    provenance: ProvenanceNode = resolve_defaults_with_provenance(config_cls, given)
    resolved = deepcopy(given)
    apply_default_updates(
        resolved,
        ((path, deepcopy(value)) for path, value in provenance.recorded_defaults()),
    )

    assert from_dict(config_cls, resolved) == from_dict(config_cls, given)

    given_paths = _given_paths(given)
    for path, _ in provenance.recorded_defaults():
        assert tuple(path) not in given_paths
    for path in provenance.unrecorded_defaults():
        assert tuple(path) not in given_paths


@pytest.mark.parametrize("recipe", RECIPES, ids=lambda recipe: recipe.name)
def test_recipe_matches_dacite_for_every_given_option(recipe: Recipe) -> None:
    """Each branch holds when given, omitted or partial."""
    config_cls = make_dataclass(
        "Generated",
        [
            ("base", int, 0),
            (recipe.name, recipe.annotation, recipe.default),
        ],
    )

    for chosen, base in itertools.product((OMIT, *recipe.values), (OMIT, 7)):
        given: dict[str, Any] = {}
        if base is not OMIT:
            given["base"] = base
        if chosen is not OMIT:
            given[recipe.name] = chosen
        _assert_resolved_matches_dacite(config_cls, given)


def test_mixed_fields_match_dacite() -> None:
    """Combinations of branches resolve to what dacite constructs."""
    config_cls = make_dataclass("Mixed", [(r.name, r.annotation, r.default) for r in RECIPES])

    patterns: list[dict[str, Any]] = [{}]
    for recipe in RECIPES:
        if recipe.values:
            patterns.append({recipe.name: recipe.values[0]})
    for first, second in itertools.pairwise(RECIPES):
        if first.values and second.values:
            patterns.append({first.name: first.values[0], second.name: second.values[-1]})
    patterns.append({recipe.name: recipe.values[0] for recipe in RECIPES if recipe.values})

    for given in patterns:
        _assert_resolved_matches_dacite(config_cls, given)


def test_scalar_first_union_leaves_default_to_dacite() -> None:
    """A scalar-first union records no defaults."""

    @dataclass
    class Config:
        legacy: str | Inner = field(default_factory=Inner)

    provenance = resolve_defaults_with_provenance(Config, {})

    assert list(provenance.recorded_defaults()) == []
    assert provenance[("legacy",)].default is UNCAPTURED
    _assert_resolved_matches_dacite(Config, {})


def test_dict_of_dataclasses_round_trips() -> None:
    @dataclass
    class Config:
        keyed: dict[str, Inner] = field(default_factory=dict)

    _assert_resolved_matches_dacite(Config, {"keyed": {"k": {"x": 4}}})
