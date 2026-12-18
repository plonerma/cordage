"""The engine that executes an experiment.

Parses arguments into a config dataclass (``RunContext``), builds the
keyword arguments for the wrapped function, and calls it (once per
trial, for a series). The run lifecycle itself (output directory,
start/end) lives on the record in ``cordage.experiment``; logging
handler setup lives in ``cordage.logging_setup``.
"""

import dataclasses
import inspect
import sys
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from os import PathLike
from typing import TYPE_CHECKING, Any

from docstring_parser import parse as parse_docstring

from cordage.cli import CONFIG_FILES_KEY, CordageArgumentParser
from cordage.config_resolution import (
    ConfigSource,
    MergedConfig,
    load_config_sources,
    merge_config_sources,
    record_generated_output_dir,
    resolve_defaults_with_provenance,
)
from cordage.exceptions import ConfigConflictError
from cordage.experiment import Experiment, Series, Trial
from cordage.run_stack import track_experiment
from cordage.series_spec import SeriesSpec
from cordage.type_defs import ConfigClass, Status, TrialIndices
from cordage.utils.field_path import ConfigFieldPath
from cordage.utils.log import logger
from cordage.utils.provenance import Origin
from cordage.utils.type_resolution import config_output_dir_type, resolve_type_annotations

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

    from cordage.settings import Settings
    from cordage.utils.type_resolution import UnresolvedAnnotation


def _unresolved_parameter_error(name: str, failure: "UnresolvedAnnotation") -> TypeError:
    msg = (
        f"Cannot resolve the annotation of parameter `{name}` "
        f"({failure.annotation!r}): {failure.error}."
    )
    return TypeError(msg)


def build_func_kwargs(
    *,
    func_parameters: Mapping[str, inspect.Parameter],
    func_hints: dict[str, Any],
    settings: "Settings",
    trial: "Trial",
) -> dict[str, Any]:
    """Construct the keyword arguments for the wrapped function."""
    func_kw: dict[str, Any] = {}

    for name, param in func_parameters.items():
        if param.kind == param.POSITIONAL_ONLY:
            msg = f"Cordage does not support positional-only parameters (`{name}`)."
            raise TypeError(msg)

        if name == settings.param_name_config:
            # build the typed config from the record
            assert trial.config_cls is not None
            func_kw[name] = trial.manifest.typed_config(trial.config_cls)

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


def run_experiment(
    experiment: "Experiment",
    func: "Callable[..., Any]",
    *,
    settings: "Settings",
    func_parameters: Mapping[str, inspect.Parameter],
    func_hints: dict[str, Any],
) -> None:
    """Execute a given experiment.

    The function is called with the configuration given by the
    experiment; a series is executed by executing each of its trials.
    """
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
                run_experiment(
                    trial,
                    func,
                    settings=settings,
                    func_parameters=func_parameters,
                    func_hints=func_hints,
                )


class RunContext:
    """Wrapper for a function which accepts a dataclass configuration.

    This class can be used to:
    - parse arguments matching the config dataclass,
    - build a dictionary of the arguments expected by the function, and
    - call the function for each trial in a series.
    """

    settings: "Settings"
    main_config_cls: type["DataclassInstance"]
    description: str | None
    argument_parser: CordageArgumentParser
    _func: "Callable"
    _func_parameters: Mapping[str, inspect.Parameter]
    _func_hints: dict[str, Any]
    _func_name: str

    usage_str: str = "%(prog)s [-h] [config_file ...] <configuration options to overwrite>"

    def __init__(
        self,
        func: "Callable",  # expects a dataclass
        settings: "Settings",
        description: str | None = None,
        config_cls: type[ConfigClass] | None = None,
    ) -> None:
        self.settings = settings

        # Function-derived state is fixed at construction.
        self._func = func
        self._func_parameters = inspect.signature(func).parameters
        self._func_hints, func_failures = resolve_type_annotations(func)
        self._func_name = getattr(func, "__name__", "unnamed-function")

        config_param = settings.param_name_config
        if config_param not in self.func_parameters:
            msg = f"Callable must accept config argument (as `{config_param}`)."
            raise TypeError(msg)
        if config_param in func_failures:
            raise _unresolved_parameter_error(config_param, func_failures[config_param])

        output_dir_param = settings.param_name_output_dir
        if not settings.config_only and output_dir_param in func_failures:
            raise _unresolved_parameter_error(output_dir_param, func_failures[output_dir_param])

        # Derive the configuration class.
        derived_cls: type[DataclassInstance] | None = config_cls
        if derived_cls is None:
            derived_cls = self.func_hints.get(config_param)
        if not dataclasses.is_dataclass(derived_cls):
            msg = (
                "Configuration class could not be derived: Either pass a configuration dataclass "
                "via `config_cls` or annotate the configuration parameter "
                f"`{config_param}` with a dataclass (got: {derived_cls!r})."
            )
            raise TypeError(msg)
        # Fail at setup in every mode: an unresolvable annotation would
        # otherwise skip the origin and the injected value.
        config_output_dir_type(derived_cls, settings.param_name_output_dir)
        self.main_config_cls = derived_cls

        if description is None:
            description = (
                parse_docstring(func.__doc__).short_description
                if func.__doc__ is not None
                else self.func_name
            )
        self.description = description

        self.argument_parser = CordageArgumentParser(
            self.settings,
            description=self.description,
            usage_str=self.usage_str,
            config_cls=self.main_config_cls,
        )

    @property
    def func(self) -> "Callable":
        return self._func

    @property
    def func_parameters(self) -> Mapping[str, inspect.Parameter]:
        return self._func_parameters

    @property
    def func_hints(self) -> dict[str, Any]:
        return self._func_hints

    @property
    def func_name(self) -> str:
        return self._func_name

    def parse_args(self, args: list[str] | None = None) -> "Experiment":
        """Parse the command line arguments.

        Args:
            args: A list of arguments (usually from the CLI). If
              none, sys.argv[1:] is used.

        Returns:
            The resulting experiment (the resulting configuration of the
            experiment) is the result of the default values, a
            potentially loaded config file, and parameters passed via
            the CLI args.
        """
        if args is None:
            # args default to the system args
            args = sys.argv[1:]
        else:
            args = list(args)

        # construct parser
        argument_data: dict = vars(self.argument_parser.parse_args(args))

        config_paths = argument_data.pop(CONFIG_FILES_KEY, None)
        sources = (
            load_config_sources(config_paths, settings=self.settings)
            if config_paths is not None
            else []
        )
        sources.append(
            ConfigSource.from_data(argument_data, Origin(kind="cli"), settings=self.settings)
        )
        inputs = merge_config_sources(sources, settings=self.settings)
        return self._build_experiment(
            inputs, {"description": self.description, "parsed_arguments": args}
        )

    def _build_experiment(
        self, inputs: MergedConfig, additional_info: dict[str, Any]
    ) -> "Experiment":
        """Build and return an experiment from merged inputs."""
        record_generated_output_dir(inputs.origins, self.main_config_cls, self.settings)

        resolved_origins = resolve_defaults_with_provenance(
            self.main_config_cls, inputs.base_config, provenance=inputs.origins
        )

        series_kw: dict[str, Any] = {}
        if not self.settings.config_only:
            series_kw["output_dir"] = inputs.output_dir

        series: Series = Series.from_fields(
            series_spec=inputs.series_spec,
            trial_indices=inputs.trial_indices,
            base_config=inputs.base_config,
            config_cls=self.main_config_cls,
            function=self.func_name,
            settings=self.settings,
            status=Status.PENDING,
            additional_info=additional_info,
            provenance=resolved_origins,
            **series_kw,
        )

        series.manifest.provenance.check_overlaps(error=self.settings.overlap_error)

        if not self.settings.config_only:
            series.manifest.comment = inputs.comment

        logger.debug("%d experiments found in configuration", len(series))

        return next(iter(series)) if series.is_singular else series

    def _validate_programmatic_config(self, values: dict[str, Any]) -> None:
        if self.settings.config_only:
            return
        reserved = self.settings.reserved_keys()
        for key in values:
            name = ConfigFieldPath.parse(key)[0] if isinstance(key, str) else key
            if name in reserved:
                msg = (
                    f"Reserved key '{name}' cannot be passed programmatically; "
                    "use the matching argument."
                )
                raise ConfigConflictError(msg)

    def from_configuration(
        self,
        config: dict[str, Any] | None = None,
        base_config: dict[str, Any] | None = None,
        series_spec: SeriesSpec | None = None,
        trial_indices: TrialIndices | None = None,
        *,
        output_dir: str | PathLike | None = None,
        comment: str | None = None,
    ) -> "Experiment":
        """Build an experiment from an already-parsed configuration.

        Pass either `config` for a single trial, or `base_config` and
        `series_spec` for a series. Supplied values get `api` origins;
        defaults are resolved from the attached config class.
        """
        _usage = "Either pass `config` or `base_config` and `series_spec`"

        if config is not None:
            if base_config is not None or series_spec is not None or trial_indices is not None:
                msg = "Pass either `config` or `base_config` and `series_spec`, not both."
                raise ValueError(msg)
            values = config
        else:
            if base_config is None or series_spec is None:
                raise ValueError(_usage)
            values = base_config

        if not isinstance(values, dict):
            msg = f"Configuration must be a dict, got {type(values).__name__}."
            raise TypeError(msg)
        self._validate_programmatic_config(values)

        source = ConfigSource.from_data(values, Origin(kind="api"), settings=self.settings)
        source.output_dir = output_dir
        source.comment = comment
        source.series_spec = series_spec
        source.trial_indices = trial_indices
        inputs = merge_config_sources([source], settings=self.settings)
        return self._build_experiment(inputs, {"description": self.description})

    def execute(self, experiment: "Experiment") -> None:
        """Execute a given experiment.

        The function of this context is called with the configuration
        given by the experiment.
        """
        return run_experiment(
            experiment,
            self.func,
            settings=self.settings,
            func_parameters=self.func_parameters,
            func_hints=self.func_hints,
        )
