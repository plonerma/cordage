"""The engine that executes an experiment.

Parses arguments into a config dataclass (``RunContext``), builds the
keyword arguments for the wrapped function, and calls it (once per
trial, for a series). The run lifecycle itself (output directory,
logging, start/end) lives on the record in ``cordage.experiment``.
"""

import dataclasses
import inspect
import sys
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

from docstring_parser import parse as parse_docstring

from cordage.cli import RunParser, remove_missing_values
from cordage.exceptions import InvalidValueError
from cordage.experiment import Experiment, Series, Trial
from cordage.run_stack import track_experiment
from cordage.series_spec import SeriesSpec
from cordage.type_defs import ConfigClass, Status, TrialIndices
from cordage.utils.dict_io import read_dict_from_file
from cordage.utils.log import logger
from cordage.utils.nested import nest_items, nested_update
from cordage.utils.type_resolution import resolve_type_annotations

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

    from cordage.settings import Settings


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

    usage_str: str = "%(prog)s [-h] [config_file] <configuration options to overwrite>"

    def __init__(
        self,
        func: "Callable",  # expects a dataclass
        settings: "Settings",
        description: str | None = None,
        config_cls: type[ConfigClass] | None = None,
    ) -> None:
        self.settings = settings
        self.set_function(func)
        self.set_config_cls(config_cls)
        self.set_description(description)
        self.construct_argument_parser()

    def set_description(self, description: str | None = None) -> None:
        if description is None:
            if self.func.__doc__ is not None:
                self.description = parse_docstring(self.func.__doc__).short_description
            else:
                self.description = self.func_name

        else:
            self.description = description

    def set_config_cls(self, config_cls: type["DataclassInstance"] | None = None) -> None:
        # derive configuration class
        if config_cls is None:
            config_cls = self.func_hints.get(self.settings.param_name_config)

        if not dataclasses.is_dataclass(config_cls):
            msg = (
                "Configuration class could not be derived: Either pass a configuration dataclass "
                "via `config_cls` or annotate the configuration parameter "
                f"`{self.settings.param_name_config}` with a dataclass (got: {config_cls!r})."
            )
            raise TypeError(msg)

        self.main_config_cls = config_cls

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

    def set_function(self, func: "Callable") -> None:
        self._func = func
        self._func_parameters = inspect.signature(func).parameters
        self._func_hints = resolve_type_annotations(func)
        self._func_name = getattr(self.func, "__name__", "unnamed-function")

        if self.settings.param_name_config not in self.func_parameters:
            msg = f"Callable must accept config argument (as `{self.settings.param_name_config}`)."
            raise TypeError(msg)

    def construct_argument_parser(self) -> None:
        """Construct an argparser for a given config class."""
        parser = RunParser(
            self.settings,
            description=self.description,
            usage_str=self.usage_str,
        )
        self.argument_parser = parser.build(self.main_config_cls)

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
        try:
            argument_data: dict = vars(self.argument_parser.parse_args(args))
        except SystemExit as e:
            if e.code == 0:
                raise e
            else:
                msg = "Passed value is invalid"
                raise InvalidValueError(msg) from e

        argument_data = remove_missing_values(argument_data)

        conf_file_comment: str | None = None
        cli_series_comment: str | None = None

        series_kw = {}

        if not self.settings.config_only:
            cli_series_comment = argument_data.pop(self.settings._experiment_comment_key, None)
            series_kw["output_dir"] = argument_data.pop(self.settings._output_dir_key, None)

        config_path = argument_data.pop(".", None)

        argument_data: dict[str, Any] | None = nest_items(argument_data.items())
        series_spec: list[dict] | dict[str, list] | None

        if config_path is not None:
            new_conf_data = read_dict_from_file(config_path)

            new_conf_data = nest_items(new_conf_data.items())

            series_spec = new_conf_data.pop(self.settings._series_spec_key, None)

            nested_update(new_conf_data, argument_data)

            argument_data = new_conf_data

            if not self.settings.config_only:
                # another series comment might be given via the config
                # file; in this case, the two comments are combined
                conf_file_comment = argument_data.pop(self.settings._experiment_comment_key, None)
        else:
            series_spec = None

        # series skip might be given via the command line
        # ("--series-skip <n>") or a config file "__series-skip__"
        trial_indices: TrialIndices | None = argument_data.pop(
            self.settings._trial_indices_key, None
        )
        base_config: dict[str, Any] | None = argument_data
        config_cls = self.main_config_cls

        series: Series = Series(
            series_spec=series_spec,
            trial_indices=trial_indices,
            base_config=base_config,
            config_cls=config_cls,
            function=self.func_name,
            settings=self.settings,
            status=Status.PENDING,
            additional_info={"description": self.description, "parsed_arguments": args},
            **series_kw,
        )

        if not self.settings.config_only:
            if cli_series_comment is not None and conf_file_comment is not None:
                series.comment = conf_file_comment + "\n\n" + cli_series_comment
            else:
                series.comment = conf_file_comment or cli_series_comment or ""

        logger.debug("%d experiments found in configuration", len(series))

        if series.is_singular:
            return next(iter(series))
        else:
            return series

    def from_configuration(
        self,
        config: Any | None = None,
        base_config: dict | None = None,
        series_spec: SeriesSpec | None = None,
        trial_indices: TrialIndices | None = None,
        comment: str | None = None,
    ) -> "Experiment":
        """Build an experiment from an already-parsed configuration.

        Either pass `config` (a single-trial experiment) or
        `base_config` and `series_spec` (a series).
        """
        _usage = "Either pass `config` or `base_config` and `series_spec`"

        if config is not None:
            if base_config is not None or series_spec is not None or trial_indices is not None:
                msg = "Pass either `config` or `base_config` and `series_spec`, not both."
                raise ValueError(msg)

            trial: Trial = Trial(
                function=self.func_name,
                config=config,
                settings=self.settings,
                additional_info={"description": self.description},
            )

            if comment is not None:
                trial.comment = comment

            return trial

        else:
            if base_config is None or series_spec is None:
                raise ValueError(_usage)

            series: Series = Series(
                function=self.func_name,
                base_config=base_config,
                settings=self.settings,
                series_spec=series_spec,
                trial_indices=trial_indices,
                additional_info={"description": self.description},
            )
            if comment is not None:
                series.comment = comment
            return series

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
