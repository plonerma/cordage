import logging
import sys
from collections.abc import Callable
from dataclasses import replace
from os import PathLike
from typing import TYPE_CHECKING

from cordage import exceptions
from cordage.context import FunctionContext, experiment_stack
from cordage.experiment import Experiment, Series, Trial
from cordage.global_config import GlobalConfig
from cordage.metadata import Metadata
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
    global_config: PathLike | dict | GlobalConfig | None = None,
    **kw,
) -> Experiment:
    try:
        _global_config = replace(experiment_stack.derive_global_config(global_config), **kw)

        context = FunctionContext(
            func,
            description=description,
            config_cls=config_cls,
            global_config=_global_config,
        )
        experiment = context.parse_args(args)
        context.execute(experiment)
        return experiment
    except exceptions.CordageError as e:
        if _global_config.catch_exception:
            logger.critical(str(e))
            sys.exit(1)
        else:
            raise


__all__ = [
    "Experiment",
    "FunctionContext",
    "GlobalConfig",
    "Metadata",
    "Series",
    "Status",
    "Trial",
    "exceptions",
    "run",
]
