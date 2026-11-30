import logging
import sys
from collections.abc import Callable
from dataclasses import replace
from os import PathLike
from typing import TYPE_CHECKING

from cordage import exceptions
from cordage.context import FunctionContext
from cordage.experiment import Experiment, Series, Trial
from cordage.manifest import Manifest
from cordage.settings import Settings, resolve_settings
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
    effective_settings = None
    try:
        effective_settings = replace(resolve_settings(settings), **kw)

        context = FunctionContext(
            func,
            description=description,
            config_cls=config_cls,
            settings=effective_settings,
        )
        experiment = context.parse_args(args)
        context.execute(experiment)
        return experiment
    except exceptions.CordageError as e:
        # `effective_settings` is only bound if settings resolution
        # succeeded; if it failed, fall back to the default settings.
        if (effective_settings or Settings()).catch_exception:
            logger.critical(str(e), exc_info=True)
            sys.exit(1)
        else:
            raise


__all__ = [
    "Experiment",
    "FunctionContext",
    "Manifest",
    "Series",
    "Settings",
    "Status",
    "Trial",
    "exceptions",
    "run",
]
