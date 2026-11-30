"""An experiment created via ``cordage.run`` is carried through its
lifecycle here: logging is set up for the run, the target function is
called with the configured arguments, and the outcome (status, timing,
result) is recorded in the manifest.
"""

import logging
import shutil
from contextlib import nullcontext
from datetime import datetime, timezone
from itertools import count
from math import floor, log10
from os import getpid
from pathlib import Path
from traceback import format_exception
from typing import TYPE_CHECKING, Any

from cordage.run_stack import track_experiment
from cordage.type_defs import Status
from cordage.utils.log import logger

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
    for log, handler in experiment.log_handlers:
        handler.close()
        log.removeHandler(handler)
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


def create_output_dir(experiment: "Experiment") -> Path:
    if experiment.manifest.output_dir is not None:
        experiment.output_dir.mkdir(parents=True, exist_ok=True)
        experiment.set_output_dir(experiment.output_dir)
        return experiment.output_dir

    tried_paths: set[Path] = set()
    suffix = ""

    for i in count(1):
        if i > 1:
            level = floor(log10(i) / 2) + 1
            suffix = "_" * level + str(i).zfill(2 * level)

        path = experiment.settings.base_output_dir / experiment.settings.output_dir_format.format(
            **experiment.manifest.__dict__,
            collision_suffix=suffix,
        )

        if path in tried_paths:
            # suffix was already tried: assume that further tries
            # wont resolve this collision
            msg = f"Path {path} does already exist - collision could not be avoided."
            raise RuntimeError(msg)

        try:
            path.mkdir(parents=True, exist_ok=False)
            experiment.set_output_dir(path)
            return path
        except FileExistsError:
            if experiment.settings.overwrite_existing:
                logger.warning(
                    "Path %s already exists. Replacing directory with new one.", str(path)
                )
                shutil.rmtree(path)
                path.mkdir(parents=True)
                experiment.set_output_dir(path)
                return path
            else:
                tried_paths.add(path)

    # `count(1)` never terminates, so this is unreachable; it exists to
    # make the return type explicit to type checkers.
    msg = "Could not create output directory."
    raise RuntimeError(msg)  # pragma: no cover


def start_experiment(experiment: "Experiment") -> None:
    """Start the execution of an experiment.

    Set start time, create output directory, registers run, etc.
    """
    assert experiment.config_cls is not None
    assert not experiment.status.has_started, (
        f"{type(experiment).__name__} has already been started."
    )
    experiment.manifest.start_time = datetime.now(timezone.utc).astimezone()
    experiment.manifest.status = Status.RUNNING
    experiment.manifest.additional_info["process_id"] = getpid()
    create_output_dir(experiment)
    experiment.save_manifest()
    experiment.save_annotations()
    setup_logging(experiment)


def end_experiment(experiment: "Experiment", status: Status) -> None:
    """End the execution of an experiment.

    Write manifest, close logs, etc.
    """
    experiment.manifest.end_time = datetime.now(timezone.utc).astimezone()
    experiment.manifest.status = status
    experiment.save_manifest()
    experiment.save_annotations()
    teardown_logging(experiment)


def handle_exception(
    experiment: "Experiment",
    exc_type,
    exc_value,
    traceback,
) -> None:
    traceback_string = "".join(format_exception(exc_type, value=exc_value, tb=traceback))

    logger.exception("", exc_info=(exc_type, exc_value, traceback))
    experiment.manifest.additional_info["exception"] = {
        "short": repr(exc_value),
        "traceback": traceback_string,
    }
