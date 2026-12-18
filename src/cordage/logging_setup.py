"""Run-scoped logging handlers, kept separate from the run lifecycle."""

import logging
from pathlib import Path

from cordage.settings import Settings

try:
    import colorlog
except ImportError:
    colorlog = None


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


def _make_file_handler(path: Path) -> logging.Handler:
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-8s %(name)s:%(filename)s:%(lineno)d - %(message)s"
    )
    handler = logging.FileHandler(path)
    handler.setFormatter(formatter)
    return handler


def setup_logging(
    settings: Settings, *, log_path: Path, is_toplevel: bool
) -> list[tuple[logging.Logger, logging.Handler]]:
    """Attach handlers for one run and return them for later teardown.

    Cordage's own messages go to the ``cordage`` logger, which does
    not propagate. The user's logs go to the root logger; if
    ``capture_user_logs`` is enabled (the default), matching handlers
    are attached to the root logger as well, so user logs land in the
    console (top-level runs only, and only if the root logger has no
    handlers of its own) and in the run's log file. One file handler
    is shared by both loggers, so each record reaches one of them.
    """
    cordage_logger = logging.getLogger("cordage")
    cordage_logger.propagate = False
    if cordage_logger.level == logging.NOTSET:
        cordage_logger.setLevel(logging.INFO)

    if not settings.logging_use:
        return []

    handlers: list[tuple[logging.Logger, logging.Handler]] = []

    def attach(log: logging.Logger, handler: logging.Handler) -> None:
        log.addHandler(handler)
        handlers.append((log, handler))

    # cordage's own logger: stream (top-level runs only) + file
    if settings.logging_to_stream and is_toplevel:
        attach(cordage_logger, _make_stream_handler())

    file_handler: logging.Handler | None = None
    if settings.logging_to_file:
        file_handler = _make_file_handler(log_path)
        attach(cordage_logger, file_handler)

    # the user's (root) logger: file always, stream only if root is
    # unconfigured
    if settings.capture_user_logs:
        root = logging.getLogger()
        root_had_handlers = bool(root.handlers)

        if file_handler is not None:
            attach(root, file_handler)

        if not root_had_handlers and settings.logging_to_stream and is_toplevel:
            attach(root, _make_stream_handler())

    return handlers


def teardown_logging(handlers: list[tuple[logging.Logger, logging.Handler]]) -> None:
    """Detach and close all handlers returned by `setup_logging`."""
    for log, handler in handlers:
        log.removeHandler(handler)
    for handler in {handler for _, handler in handlers}:
        handler.close()
