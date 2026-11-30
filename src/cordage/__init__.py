import logging
import sys
from collections.abc import Callable
from dataclasses import replace
from os import PathLike
from typing import TYPE_CHECKING

from cordage import exceptions
from cordage.context import FunctionContext, experiment_stack
from cordage.experiment import Experiment, Series, Trial
from cordage.metadata import Metadata
from cordage.settings import Settings
from cordage.type_defs import Status

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

logger = logging.getLogger("cordage")


def run(
    func: Callable,
    args: list[str] | None = None,
    *,
    description: str | None = None,
    config_cls: type["DataclassInstance"] | None = None,
    settings: PathLike | dict | Settings | None = None,
    **kw,
) -> Experiment:
    try:
        _settings = replace(experiment_stack.derive_settings(settings), **kw)

        context = FunctionContext(
            func,
            description=description,
            config_cls=config_cls,
            settings=_settings,
        )
        experiment = context.parse_args(args)
        context.execute(experiment)
        return experiment
    except exceptions.CordageError as e:
        if _settings.catch_exception:
            logger.critical(str(e))
            sys.exit(1)
        else:
            raise


__all__ = [
    "Experiment",
    "FunctionContext",
    "Metadata",
    "Series",
    "Settings",
    "Status",
    "Trial",
    "exceptions",
    "run",
]
