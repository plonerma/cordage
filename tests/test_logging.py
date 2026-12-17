import dataclasses
import logging
from pathlib import Path
from typing import cast

import pytest
from config_classes import SimpleConfig as Config

import cordage
from cordage import Series
from cordage.exceptions import ConfigConflictError
from cordage.runner import RunContext
from cordage.utils.provenance import Origin, ProvenanceNode


@pytest.mark.timeout(1)
def test_nested_trial_logging(settings, caplog):
    def foo(config: Config):  # noqa: ARG001
        log = logging.getLogger("test-logger")

        log.warning("in_inner_trial")

    def bar(config: Config, cordage_trial):  # noqa: ARG001
        log = logging.getLogger("test-logger")

        log.warning("before_inner_trial")

        inner_trial = cordage.run(foo, args=[], settings=settings)

        log.warning("after_inner_trial")

        assert inner_trial.parent_dir == cordage_trial.output_dir

    with caplog.at_level(logging.WARNING):
        cordage.run(bar, args=[], settings=settings)

    messages = [record.getMessage() for record in caplog.records]
    assert messages.count("in_inner_trial") == 1
    assert messages.index("before_inner_trial") < messages.index("in_inner_trial")
    assert messages.index("in_inner_trial") < messages.index("after_inner_trial")


@pytest.mark.timeout(1)
def test_nested_series_logging(settings, caplog, resources_path):
    def foo(config: Config):
        log = logging.getLogger("test-logger")

        log.warning(f"in_inner_trial_{config.a}")

    def bar(config: Config, cordage_trial):  # noqa: ARG001
        log = logging.getLogger("test-logger")

        log.warning("before_inner_trial")

        inner_series = cordage.run(
            foo, args=[str(resources_path / "series_simple.yaml")], settings=settings
        )

        log.warning("after_inner_trial")

        assert inner_series.parent_dir == cordage_trial.output_dir
        for trial in cast(Series, inner_series):
            assert trial.parent_dir == inner_series.output_dir

    with caplog.at_level(logging.WARNING):
        cordage.run(bar, args=[], settings=settings)

    messages = [record.getMessage() for record in caplog.records]
    assert messages.count("in_inner_trial_1") == 1
    assert messages.count("in_inner_trial_2") == 1
    assert messages.count("in_inner_trial_3") == 1
    assert messages.index("before_inner_trial") < messages.index("in_inner_trial_1")
    assert messages.index("in_inner_trial_1") < messages.index("in_inner_trial_2")
    assert messages.index("in_inner_trial_2") < messages.index("in_inner_trial_3")
    assert messages.index("in_inner_trial_3") < messages.index("after_inner_trial")


def test_run_does_not_touch_root_logger(settings):
    """A run must not attach handlers to the root logger."""
    root = logging.getLogger()
    before = list(root.handlers)

    def func(config: Config):
        pass

    cordage.run(func, args=[], settings=settings)

    assert list(root.handlers) == before


def test_context_manager_returns_experiment(settings):
    def func(config: Config):
        pass

    context = RunContext(func, settings=settings)
    exp = context.parse_args([])

    with exp as entered:
        assert entered is exp


def test_user_logs_written_to_experiment_log(settings):
    def func(config: Config):  # noqa: ARG001
        logging.getLogger("test-logger").warning("user_log_line")

    exp = cordage.run(func, args=[], settings=settings)

    log_text = (exp.output_dir / "cordage.log").read_text()
    assert log_text.count("user_log_line") == 1


def test_cordage_logs_written_to_experiment_log(settings):
    def func(config: Config):
        pass

    exp = cordage.run(func, args=[], settings=settings)

    log_text = (exp.output_dir / "cordage.log").read_text()
    assert log_text.count("started") == 1


def test_capture_user_logs_disabled(settings):
    settings = dataclasses.replace(settings, capture_user_logs=False)

    def func(config: Config):  # noqa: ARG001
        logging.getLogger("test-logger").warning("user_log_line")

    exp = cordage.run(func, args=[], settings=settings)

    log_text = (exp.output_dir / "cordage.log").read_text()
    assert "user_log_line" not in log_text
    # cordage's own logs are still written
    assert "started" in log_text


def _log_file_handlers(logger, path):
    return [
        handler
        for handler in logger.handlers
        if isinstance(handler, logging.FileHandler) and Path(handler.baseFilename) == path
    ]


def test_log_file_opened_once(settings, monkeypatch):
    """One run opens its log file once, not once per logger."""
    opened = []
    original_file_handler = logging.FileHandler

    def tracking_file_handler(path, *args, **kwargs):
        handler = original_file_handler(path, *args, **kwargs)
        opened.append(Path(handler.baseFilename))
        return handler

    monkeypatch.setattr(logging, "FileHandler", tracking_file_handler)

    def func(config: Config):
        pass

    exp = cordage.run(func, args=[], settings=settings)

    assert opened == [exp.log_path]


def test_file_handler_shared_by_cordage_and_root_loggers(settings):
    def func(config: Config):
        pass

    exp = RunContext(func, settings=settings).parse_args([])
    exp.start()
    try:
        cordage_logger = logging.getLogger("cordage")
        root = logging.getLogger()
        cordage_file_handlers = _log_file_handlers(cordage_logger, exp.log_path)
        root_file_handlers = _log_file_handlers(root, exp.log_path)

        assert len(cordage_file_handlers) == 1
        assert root_file_handlers == cordage_file_handlers
        assert Path(cordage_file_handlers[0].baseFilename) == exp.log_path
    finally:
        exp._teardown_logging()


def test_capture_user_logs_disabled_keeps_file_handler_on_cordage(settings):
    settings = dataclasses.replace(settings, capture_user_logs=False)

    def func(config: Config):
        pass

    exp = RunContext(func, settings=settings).parse_args([])
    exp.start()
    try:
        cordage_file_handlers = _log_file_handlers(logging.getLogger("cordage"), exp.log_path)
        root_file_handlers = _log_file_handlers(logging.getLogger(), exp.log_path)

        assert len(cordage_file_handlers) == 1
        assert root_file_handlers == []
    finally:
        exp._teardown_logging()


def _handler_snapshot():
    cordage_logger = logging.getLogger("cordage")
    root = logging.getLogger()
    return cordage_logger, root, list(cordage_logger.handlers), list(root.handlers)


def _remove_new_handlers(log, before):
    for handler in list(log.handlers):
        if handler not in before:
            log.removeHandler(handler)
            handler.close()


def test_handlers_removed_when_final_save_fails(settings, monkeypatch):
    cordage_logger, root, before_cordage, before_root = _handler_snapshot()
    calls = []

    def failing_save(manifest):
        calls.append(manifest)
        if len(calls) == 2:
            msg = "disk full"
            raise OSError(msg)

    monkeypatch.setattr("cordage.manifest.save_manifest", failing_save)

    def func(config: Config):
        pass

    try:
        with pytest.raises(OSError, match="disk full"):
            cordage.run(func, args=[], settings=settings)
        assert list(cordage_logger.handlers) == before_cordage
        assert list(root.handlers) == before_root
    finally:
        _remove_new_handlers(cordage_logger, before_cordage)
        _remove_new_handlers(root, before_root)


def test_handlers_removed_when_start_fails_on_overlap(settings):
    cordage_logger, root, before_cordage, before_root = _handler_snapshot()
    provenance = ProvenanceNode.mapping()
    provenance.assign_source(("a",), 1, Origin(kind="cli"))
    provenance.assign_source(("a",), 2, Origin(kind="file", source=Path("config.json")))
    manifest = cordage.Manifest(
        function="func",
        settings=dataclasses.replace(settings, overlap_error=True),
        configuration={"a": 1},
        provenance=provenance,
    )
    trial = cordage.Trial(manifest, config_cls=Config)

    try:
        with pytest.raises(ConfigConflictError):
            trial.start()
        assert list(cordage_logger.handlers) == before_cordage
        assert list(root.handlers) == before_root
    finally:
        _remove_new_handlers(cordage_logger, before_cordage)
        _remove_new_handlers(root, before_root)
