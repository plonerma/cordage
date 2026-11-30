import logging
import shutil
from collections.abc import Generator, Iterable, Iterator
from copy import deepcopy
from datetime import datetime, timezone
from itertools import chain, count, product
from json.decoder import JSONDecodeError
from math import floor, log10
from os import PathLike, getpid
from pathlib import Path
from traceback import format_exception
from typing import (
    Any,
    Generic,
    Literal,
    overload,
)

from dacite import DaciteError

try:
    import colorlog
except ImportError:
    colorlog = None


from cordage.annotations import AnnotationsMixin
from cordage.manifest import Manifest
from cordage.store import load_manifest, manifest_path, save_manifest
from cordage.type_defs import ConfigClass, Status, TrialIndices, TrialIndicesEntry
from cordage.utils.log import logger
from cordage.utils.nested import flattened_items, nest_items, nested_update
from cordage.utils.serialization import from_dict
from cordage.utils.type_resolution import config_output_dir_type


class Experiment(AnnotationsMixin, Generic[ConfigClass]):
    def __init__(
        self,
        manifest: Manifest | None = None,
        /,
        config_cls: type[ConfigClass] | None = None,
        **manifest_fields,
    ):
        super().__init__()

        if manifest is not None:
            if manifest_fields:
                msg = "Pass either a Manifest or keyword arguments, not both."
                raise TypeError(msg)
            self.manifest = manifest
        else:
            self.manifest = Manifest(**manifest_fields)

        self.config_cls: type[ConfigClass] | None = config_cls
        self.log_handlers: list[logging.Handler] = []

    @property
    def settings(self):
        return self.manifest.settings

    @property
    def output_dir(self) -> Path:
        if self.manifest.output_dir is None:
            msg = f"{self.__class__.__name__} has not been started yet."
            raise RuntimeError(msg)
        return self.manifest.output_dir

    @property
    def parent_dir(self) -> Path | None:
        return self.manifest.parent_dir

    def set_output_dir(self, path: Path):
        self.manifest.output_dir = path

    @property
    def manifest_path(self):
        return manifest_path(self.output_dir)

    def save_manifest(self):
        save_manifest(self.manifest)

    @classmethod
    def load_manifest(cls, path):
        return load_manifest(path)

    def __repr__(self):
        if self.manifest.output_dir is not None:
            return f"{self.__class__.__name__} ({self.output_dir}, status: {self.status})"
        else:
            return f"{self.__class__.__name__} (status: {self.status})"

    @property
    def log_path(self) -> Path:
        return self.output_dir / self.settings.logging_filename

    @property
    def status(self) -> Status:
        return self.manifest.status

    def has_status(self, *status: Status):
        return len(status) == 0 or self.status in status

    @property
    def result(self) -> Any:
        return self.manifest.result

    def start(self):
        """Start the execution of an experiment.

        Set start time, create output directory, registers run, etc.
        """
        assert self.config_cls is not None
        assert not self.status.has_started, f"{self.__class__.__name__} has already been started."
        self.manifest.start_time = datetime.now(timezone.utc).astimezone()
        self.manifest.status = Status.RUNNING
        self.manifest.additional_info["process_id"] = getpid()
        self.create_output_dir()
        self.save_manifest()
        self.save_annotations()
        self.setup_log()

    def end(self, status: Status):
        """End the execution of an experiment.

        Write manifest, close logs, etc.
        """
        self.manifest.end_time = datetime.now(timezone.utc).astimezone()
        self.manifest.status = status
        self.save_manifest()
        self.save_annotations()
        self.teardown_log()

    def handle_exception(self, exc_type, exc_value, traceback):
        traceback_string = "".join(format_exception(exc_type, value=exc_value, tb=traceback))

        logger.exception("", exc_info=(exc_type, exc_value, traceback))
        self.manifest.additional_info["exception"] = {
            "short": repr(exc_value),
            "traceback": traceback_string,
        }

    def __enter__(self):
        self.start()
        logger.info("%s '%s' started.", self.__class__.__name__, str(self.output_dir))

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            logger.info("%s '%s' completed.", self.__class__.__name__, str(self.output_dir))
            self.end(status=Status.COMPLETE)
        elif issubclass(exc_type, KeyboardInterrupt):
            logger.warning("%s '%s' aborted.", self.__class__.__name__, str(self.output_dir))
            self.end(status=Status.ABORTED)
            return False
        else:
            self.handle_exception(exc_type, exc_value, traceback)
            logger.warning("%s '%s' failed.", self.__class__.__name__, str(self.output_dir))
            self.end(status=Status.FAILED)
            return False

    def load_data(self):
        """Synchronize to existing output directory."""
        assert self.manifest.output_dir is not None, (
            f"Cannot synchronize a {self.__class__.__name__} which has no `output_dir`."
        )

        if self.manifest.output_dir.exists():
            manifest = self.load_manifest(self.manifest.output_dir)

            if not isinstance(self.manifest.configuration, dict):
                manifest.configuration = from_dict(
                    type(self.manifest.configuration), manifest.configuration
                )

            self.manifest = manifest

            self.load_annotations()
        else:
            logger.warning(
                "Experiment directory (%s) not found. Cannot load the data.",
                str(self.manifest.output_dir),
            )

        return self

    @classmethod
    def from_path(
        cls,
        path: PathLike,
        *,
        config_cls: type[ConfigClass] | None = None,
        load_series_trials: bool = True,
    ):
        manifest: Manifest = cls.load_manifest(path)

        experiment: Experiment
        if not manifest.is_series:
            experiment = Trial(manifest, config_cls=config_cls)

        else:
            experiment = Series(manifest, config_cls=config_cls)
            if load_series_trials:
                for trial in experiment:
                    assert trial.manifest.output_dir is not None
                    if trial.manifest.output_dir.exists():
                        trial.load_data()

        experiment.load_annotations()

        return experiment

    @classmethod
    def all_from_path(
        cls, results_path: str | PathLike, *, skip_hidden: bool = True
    ) -> list["Experiment"]:
        """Load all experiments from the results_path."""
        results_path = Path(results_path)

        seen_dirs: set[Path] = set()
        experiments = []

        for p in results_path.rglob("*/cordage.json"):
            if skip_hidden and any(
                part.startswith(".") for part in (p.relative_to(results_path)).parts
            ):
                continue

            path = p.parent

            if path.parent in seen_dirs:
                # we already encountered a parent experiment (series)
                continue

            seen_dirs.add(path)

            try:
                experiments.append(cls.from_path(p.parent))
            except (JSONDecodeError, DaciteError) as exc:
                logger.warning("Couldn't load '%s': %s", str(path), str(exc))

        return sorted(experiments, key=lambda exp: exp.output_dir)

    def setup_log(self):
        logger = logging.getLogger()

        if not self.settings.logging_use:
            return

        # in this case, a StreamHandler was set up by the series
        is_toplevel = self.manifest.parent_dir is None

        handler: logging.Handler

        if self.settings.logging_to_stream and is_toplevel:
            # add colored stream handler
            format_str = "%(name)s:%(filename)s:%(lineno)d - %(message)s"

            if colorlog is not None:
                handler = colorlog.StreamHandler()
                handler.setFormatter(
                    colorlog.ColoredFormatter(
                        f"%(log_color)s%(levelname)-8s%(reset)s {format_str}"
                    )
                )
            else:
                handler = logging.StreamHandler()
                handler.setFormatter(logging.Formatter(f"%(levelname)-8s {format_str}"))

            logger.addHandler(handler)
            self.log_handlers.append(handler)

        if self.settings.logging_to_file:
            # setup logging to local output_dir
            formatter = logging.Formatter(
                "%(asctime)s %(levelname)-8s %(name)s:%(filename)s:%(lineno)d - %(message)s"
            )
            handler = logging.FileHandler(self.log_path)
            handler.setFormatter(formatter)

            logger.addHandler(handler)
            self.log_handlers.append(handler)

    def teardown_log(self):
        logger = logging.getLogger()

        for handler in self.log_handlers:
            handler.close()
            logger.removeHandler(handler)

    def create_output_dir(self):
        if self.manifest.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            self.set_output_dir(self.output_dir)
            return self.output_dir

        tried_paths: set[Path] = set()
        suffix = ""

        for i in count(1):
            if i > 1:
                level = floor(log10(i) / 2) + 1
                suffix = "_" * level + str(i).zfill(2 * level)

            path = self.settings.base_output_dir / self.settings.output_dir_format.format(
                **self.manifest.__dict__,
                collision_suffix=suffix,
            )

            if path in tried_paths:
                # suffix was already tried: assume that further tries
                # wont resolve this collision
                msg = f"Path {path} does already exist - collision could not be avoided."
                raise RuntimeError(msg)

            try:
                path.mkdir(parents=True, exist_ok=False)
                self.set_output_dir(path)
                return path
            except FileExistsError:
                if self.settings.overwrite_existing:
                    logger.warning(
                        "Path %s already exists. Replacing directory with new one.", str(path)
                    )
                    shutil.rmtree(path)
                    path.mkdir(parents=True)
                    self.set_output_dir(path)
                    return path
                else:
                    tried_paths.add(path)


class Trial(Experiment[ConfigClass]):
    def __init__(
        self,
        manifest: Manifest | None = None,
        /,
        config: dict[str, Any] | None = None,
        config_cls: type[ConfigClass] | None = None,
        **kw,
    ):
        if manifest is not None:
            if len(kw) == 0 and config is None:
                super().__init__(manifest, config_cls=config_cls)
            else:
                msg = "If manifest are provided, config and additional keywords can not be set."
                raise TypeError(msg)
        else:
            super().__init__(configuration=config, config_cls=config_cls, **kw)

        self._config: ConfigClass | None = None

    @property
    def config(self) -> ConfigClass:
        if self._config is None:
            if self.config_cls is None:
                msg = (
                    "`trial.config` is only available if the configuration was loaded with a "
                    "configuration dataclass. You could use `trial.manifest.configuration` "
                    "instead or pass `config_cls` to the trial initializer."
                )
                raise AttributeError(msg)

            if self.manifest.output_dir is not None:
                self.set_output_dir(self.manifest.output_dir)

            # Create the config object
            self._config = from_dict(
                self.config_cls,
                self.manifest.configuration,
                strict=self.manifest.settings.strict_mode,
            )

        return self._config

    def set_output_dir(self, path: Path):
        super().set_output_dir(path)

        if self.config_cls is not None:
            output_dir_type = config_output_dir_type(
                self.config_cls, self.settings.param_name_output_dir
            )

            if output_dir_type is not None:
                self.manifest.configuration["output_dir"] = path

                if self._config is not None:
                    setattr(
                        self.config,
                        self.settings.param_name_output_dir,
                        output_dir_type(path),
                    )


class Series(Experiment[ConfigClass]):
    trials: list[Trial[ConfigClass]]

    def __init__(
        self,
        manifest: Manifest | None = None,
        /,
        base_config: dict[str, Any] | None = None,
        series_spec: list[dict] | dict[str, list] | None = None,
        trial_indices: TrialIndices | None = None,
        config_cls=None,
        **kw,
    ):
        if manifest is not None:
            assert len(kw) == 0 and base_config is None and series_spec is None
            super().__init__(manifest, config_cls=config_cls)
        else:
            if isinstance(series_spec, list):
                series_spec = [
                    nest_items(flattened_items(trial_update, sep="."))
                    for trial_update in series_spec
                ]

            super().__init__(
                configuration={
                    "base_config": base_config,
                    "series_spec": series_spec,
                    "trial_indices": trial_indices,
                },
                config_cls=config_cls,
                **kw,
            )

        self.validate_series_spec()
        self.make_all_trials()

    def validate_series_spec(self):
        assert (
            self.manifest.configuration.get("series_skip", None) is None
            or self.manifest.configuration.get("series_trial", None) is None
        ), "Only one of `series_skip` and`series_trial` should be used."

        series_spec = self.series_spec

        if isinstance(series_spec, list):
            for config_update in series_spec:
                assert isinstance(config_update, dict)

        elif isinstance(series_spec, dict):

            def only_list_nodes(d):
                for v in d.values():
                    if isinstance(v, dict):
                        if not only_list_nodes(v):
                            return False
                    elif not isinstance(v, list):
                        return False
                    return True

            assert only_list_nodes(series_spec), f"Invalid series specification: {series_spec}"
        else:
            assert series_spec is None

    @property
    def base_config(self) -> dict[str, Any]:
        return self.manifest.configuration["base_config"]

    @property
    def series_spec(self) -> list[dict] | dict[str, list] | None:
        return self.manifest.configuration["series_spec"]

    @property
    def series_skip(self) -> int:
        skip: int | None = self.manifest.configuration.get("series_skip", None)

        if skip is None:
            return 0
        else:
            return skip

    @property
    def is_singular(self):
        return self.series_spec is None

    def __enter__(self):
        for i, trial in enumerate(self.trials, start=1):
            if i <= self.series_skip:
                trial.manifest.status = Status.SKIPPED
            else:
                trial.manifest.status = Status.PENDING

        if not self.is_singular:
            super().__enter__()
        # else: do nothing

    def __exit__(self, *args, **kw):
        if not self.is_singular:
            super().__exit__(*args, **kw)
        # else: do nothing

    @overload
    def get_changing_fields(self, sep: Literal[None] = None) -> set[tuple[Any, ...]]: ...

    @overload
    def get_changing_fields(self, sep: str) -> set[str]: ...

    def get_changing_fields(self, sep: str | None = None) -> set[tuple[Any, ...]] | set[str]:
        keys: set = set()

        if isinstance(self.series_spec, list):
            for trial_update in self.series_spec:
                for k, _ in flattened_items(trial_update, sep=sep):
                    keys.add(k)

        elif isinstance(self.series_spec, dict):
            for k, _ in flattened_items(self.series_spec, sep=sep):
                keys.add(k)

        return keys

    def get_trial_updates(self) -> Generator[dict, None, None]:
        if isinstance(self.series_spec, list):
            yield from self.series_spec
        elif isinstance(self.series_spec, dict):
            keys, values = zip(*flattened_items(self.series_spec, sep="."), strict=False)

            for update_values in product(*values):
                yield nest_items(zip(keys, update_values, strict=False))
        else:
            yield {}

    def _derive_len(self) -> int:
        if isinstance(self.series_spec, list):
            return len(self.series_spec)
        elif isinstance(self.series_spec, dict):
            num_trials = 1
            for _, values in flattened_items(self.series_spec):
                num_trials *= len(values)
            return num_trials
        else:
            return 1

    def __len__(self) -> int:
        if len(self.trials) != self._derive_len():
            msg = (
                f"Number of existing ({len(self.trials)}) and expected trials "
                f"({self._derive_len()}) do not match."
            )
            raise RuntimeError(msg)

        return len(self.trials)

    def make_trial(self, **kw):
        additional_info = kw.pop("additional_info", None)

        fields_to_update: dict[str, Any] = {
            "output_dir": None,
            "configuration": {},
            "additional_info": {},
            "status": Status.UNKNOWN,
            "parent_dir": None,
            **kw,
        }

        trial_manifest = self.manifest.replace(**fields_to_update)

        if additional_info is not None:
            assert isinstance(additional_info, dict)
            trial_manifest.additional_info.update(additional_info)

        return Trial(trial_manifest, config_cls=self.config_cls)

    def make_all_trials(self):
        if self.series_spec is None:
            # single trial experiment
            logger.debug("Configuration yields a single experiment.")
            single_trial = self.make_trial(configuration=self.base_config)
            single_trial.annotations = self.annotations

            if self.manifest.output_dir is not None:
                single_trial.set_output_dir(self.manifest.output_dir)

            self.trials = [single_trial]

        else:
            logger.debug(
                "The given configuration yields an experiment series with %d experiments.",
                self._derive_len(),
            )
            self.trials = []

            for i, trial_update in enumerate(self.get_trial_updates(), start=1):
                trial_configuration: dict[str, Any] = deepcopy(self.base_config)

                nested_update(trial_configuration, trial_update)

                trial = self.make_trial(
                    configuration=trial_configuration,
                    additional_info={"trial_index": i},
                )
                self.trials.append(trial)

    def __iter__(self) -> Iterator[Trial]:
        return iter(self.get_all_trials(include_skipped=False))

    def get_effective_indices(self, *, include_skipped=False) -> list[int]:
        if include_skipped:
            return list(range(1, len(self) + 1))

        entries: TrialIndices | None = self.manifest.configuration.get("trial_indices", None)

        if not entries:
            return list(range(1, len(self) + 1))

        indices: list[Iterable[int]] = []

        entry: TrialIndicesEntry
        for entry in entries:
            if isinstance(entry, int):
                indices.append([entry])
            else:
                start, end = entry

                if start is None:
                    # Indices start at 1
                    start = 1

                if end is not None:
                    # Ranges are inclusive
                    end += 1

                indices.append(range(*slice(start, end).indices(len(self) + 1)))

        # Deduplicate (maintaining the insertion order)
        return list(dict.fromkeys(chain.from_iterable(indices)))

    def get_all_trials(
        self, *, include_skipped: bool = False
    ) -> Generator[Trial[ConfigClass], None, None]:
        assert self.trials is not None

        if not self.is_singular:
            for i in self.get_effective_indices(include_skipped=include_skipped):
                trial = self.trials[i - 1]
                if self.settings.zero_pad_trial_output_dir:
                    trial_subdir = str(i).zfill(floor(log10(len(self))) + 1)
                else:
                    trial_subdir = str(i)
                trial.manifest.output_dir = self.output_dir / trial_subdir
                yield trial

        else:
            assert len(self.trials) == 1
            yield self.trials[0]
