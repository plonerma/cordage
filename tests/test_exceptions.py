import logging

import pytest
from config_classes import SimpleConfig as Config

import cordage
from cordage.runner import RunContext

log = logging.getLogger(__name__)


def test_exception_logging(settings):
    """If an (uncaught) exception is thrown in the experiment, it should
    be logged and noted in the manifest."""

    class SomeSpecificError(RuntimeError):
        pass

    def func(config: Config):  # noqa: ARG001
        msg = "Exception42"
        raise SomeSpecificError(msg)

    context = RunContext(func, settings=settings)
    trial = context.parse_args([])

    with pytest.raises(SomeSpecificError):
        context.execute(trial)

    assert trial.has_status(cordage.Status.FAILED)
    assert "exception" in trial.manifest.additional_info
    assert "Exception42" in trial.manifest.additional_info["exception"]["short"]
    assert "Exception42" in trial.manifest.additional_info["exception"]["traceback"]

    with open(trial.log_path) as f:
        log_content = f.read()

    assert "Exception42" in log_content


def test_function_without_annotation():
    def func(config):
        pass

    with pytest.raises(TypeError) as e_info:
        cordage.run(func, args=[])

    assert "Configuration class could not be derived" in str(e_info.value)


def test_function_without_config_parameter():
    def func():
        pass

    with pytest.raises(TypeError) as e_info:
        cordage.run(func, args=[])

    assert "Callable must accept config" in str(e_info.value)


def test_function_invalid_object_to_execute(settings):
    def func(config: Config):
        pass

    context = RunContext(func, settings=settings)

    with pytest.raises(TypeError) as e_info:
        context.execute(object())  # type: ignore

    assert "Passed object must be Trial or Series" in str(e_info.value)


def test_multiple_runtime_exceptions(settings):
    manifest: cordage.Manifest = cordage.Manifest(
        function="no_function", settings=settings, configuration={}
    )

    with pytest.raises(TypeError):
        exp = cordage.Experiment(manifest, settings=settings)

    exp = cordage.Experiment(function="no_function", settings=settings, configuration={})

    with pytest.raises(RuntimeError):
        log.info(str(exp.output_dir))

    # An experiment that has been created, but not started, should have
    # unknown status
    assert "status: unknown" in repr(exp)


def test_invalid_settings_exits_with_code_1():
    """A settings resolution failure must not crash with NameError."""

    def func(config: Config):
        pass

    with pytest.raises(SystemExit) as exc_info:
        cordage.run(func, args=[], settings={"nonsense_field": 1})

    assert exc_info.value.code == 1
