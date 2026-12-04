from __future__ import annotations

from dataclasses import dataclass

import pytest

import cordage


@dataclass
class ModuleLevelConfig:
    name: str = "foo"


def test_future_annotations_import(settings):
    def run(config: ModuleLevelConfig):
        assert config.name == "bar"

    cordage.run(
        run,
        ["--name", "bar"],
        config_only=True,
        settings=settings,
    )


@pytest.mark.xfail(
    strict=True,
    reason="Not supported: annotations of classes defined inside a function are "
    "strings under `from __future__ import annotations` and cannot be resolved "
    "from module globals. This is a cordage limitation, not an upstream bug.",
)
def test_future_annotations_import_hidden_config(settings):
    """A class defined inside a function cannot be resolved from module
    globals, so its annotations (strings under PEP 563)
    stay unresolvable.
    """

    @dataclass
    class HiddenConfig:
        name: str = "foo"

    def run(config: HiddenConfig):
        assert config.name == "bar"

    cordage.run(
        run,
        ["--name", "bar"],
        config_only=True,
        settings=settings,
    )
