"""This module contains the mechanics of running an experiment:
- setting up logging for it,
- calling the target function with the configured arguments, and
- recording the outcome.
"""

import logging
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

from cordage.run_stack import track_experiment

try:
    import colorlog
except ImportError:
    colorlog = None

if TYPE_CHECKING:
    from collections.abc import Callable

    from cordage.experiment import Experiment, Trial
    from cordage.settings import Settings


def _make_stream_handler() -> logging.Handler:
    format_str = "%(name)s:%(filename)s:%(lineno)d - %(message)s"

    if colorlog is not None:
        handler: logging.Handler = colorlog.StreamHandler()
        handler.setFormatter(
            colorlog.ColoredFormatter(f"%(log_color)s%(levelname)-8s%(reset)s {format_str}")
        )
    else:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(f"%(levelname)-8s {format_str}"))

    return handler


def _make_file_handler(path) -> logging.Handler:
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-8s %(name)s:%(filename)s:%(lineno)d - %(message)s"
    )
    handler = logging.FileHandler(path)
    handler.setFormatter(formatter)
    return handler


def setup_logging(experiment: "Experiment") -> None:
    """Attach stream/file handlers for this run.

    Cordage's own messages go to the ``cordage`` logger (which does
    not propagate to the root logger). The user's logs go to the root
    logger;
    if ``capture_user_logs`` is enabled (the default), matching handlers
    are attached to the root logger as well, so user logs land in the
    console (top-level runs only, and only if the root logger has no
    handlers of its own) and in the experiment's log file.

    All handlers are tracked on the experiment and removed again in
    ``teardown_logging``.
    """
    cordage_logger = logging.getLogger("cordage")
    cordage_logger.propagate = False
    if cordage_logger.level == logging.NOTSET:
        cordage_logger.setLevel(logging.INFO)

    if not experiment.settings.logging_use:
        return

    # in this case, a StreamHandler was set up by the series
    is_toplevel = experiment.manifest.parent_dir is None

    handlers: list[tuple[logging.Logger, logging.Handler]] = []

    def attach(logger: logging.Logger, handler: logging.Handler) -> None:
        logger.addHandler(handler)
        handlers.append((logger, handler))

    # cordage's own logger: stream (top-level runs only) + file
    if experiment.settings.logging_to_stream and is_toplevel:
        attach(cordage_logger, _make_stream_handler())

    if experiment.settings.logging_to_file:
        attach(cordage_logger, _make_file_handler(experiment.log_path))

    # the user's (root) logger: file always, stream only if root is
    # unconfigured
    if experiment.settings.capture_user_logs:
        root = logging.getLogger()
        root_had_handlers = bool(root.handlers)

        if experiment.settings.logging_to_file:
            attach(root, _make_file_handler(experiment.log_path))

        if not root_had_handlers and experiment.settings.logging_to_stream and is_toplevel:
            attach(root, _make_stream_handler())

    experiment.log_handlers.extend(handlers)


def teardown_logging(experiment: "Experiment") -> None:
    for logger, handler in experiment.log_handlers:
        handler.close()
        logger.removeHandler(handler)
    experiment.log_handlers.clear()
    experiment.log_handlers.clear()


def build_func_kwargs(
    *,
    func_parameters,
    func_hints: dict[str, Any],
    settings: "Settings",
    trial: "Trial",
) -> dict[str, Any]:
    """Construct the keyword arguments for the wrapped function."""
    func_kw: dict[str, Any] = {}

    for name, param in func_parameters.items():
        assert param.kind != param.POSITIONAL_ONLY, (
            "Cordage currently does not support positional only parameters."
        )

        if name == settings.param_name_config:
            # pass the configuration
            func_kw[name] = trial.config

        elif not settings.config_only:
            if name == settings.param_name_output_dir:
                # pass path to output directory
                if func_hints.get(name) is str:
                    func_kw[name] = str(trial.output_dir)
                else:
                    func_kw[name] = trial.output_dir

            elif name == settings.param_name_trial_object:
                # pass trial object
                func_kw[name] = trial

    return func_kw


def execute(
    experiment: "Experiment",
    func: "Callable[..., Any]",
    *,
    settings: "Settings",
    func_parameters,
    func_hints: dict[str, Any],
) -> None:
    """Execute a given experiment.

    The function is called with the configuration given by the
    experiment; a series is executed by executing each of its trials.
    """
    from cordage.experiment import Series, Trial  # noqa: PLC0415  # deferred: import cycle

    if not isinstance(experiment, Trial | Series):
        msg = "Passed object must be Trial or Series"
        raise TypeError(msg)

    with (
        # only use the stack if the full feature set is used
        track_experiment(experiment) if not settings.config_only else nullcontext()
    ):
        if isinstance(experiment, Trial):
            func_kw = build_func_kwargs(
                func_parameters=func_parameters,
                func_hints=func_hints,
                settings=settings,
                trial=experiment,
            )
            experiment.manifest.result = func(**func_kw)
        else:
            for trial in experiment:
                execute(
                    trial,
                    func,
                    settings=settings,
                    func_parameters=func_parameters,
                    func_hints=func_hints,
                )
