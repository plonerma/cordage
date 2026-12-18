from collections.abc import Callable
from dataclasses import replace
from os import PathLike
from typing import TYPE_CHECKING

from cordage import exceptions
from cordage.__about__ import __version__
from cordage.experiment import Experiment, Series, Trial
from cordage.manifest import Manifest
from cordage.runner import RunContext
from cordage.settings import Settings, resolve_settings
from cordage.store import ManifestCollection, load, scan
from cordage.type_defs import Status

if TYPE_CHECKING:
    from _typeshed import DataclassInstance


def run(
    func: Callable,
    args: list[str] | None = None,
    *,
    description: str | None = None,
    config_cls: type["DataclassInstance"] | None = None,
    settings: PathLike | dict | Settings | None = None,
    **kw,
) -> Experiment:
    effective_settings = replace(resolve_settings(settings), **kw)

    context = RunContext(
        func,
        description=description,
        config_cls=config_cls,
        settings=effective_settings,
    )
    experiment = context.parse_args(args)
    context.execute(experiment)
    return experiment


__all__ = [
    "Experiment",
    "Manifest",
    "ManifestCollection",
    "Series",
    "Settings",
    "Status",
    "Trial",
    "__version__",
    "exceptions",
    "load",
    "run",
    "scan",
]
