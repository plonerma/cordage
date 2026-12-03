import logging
import shutil
from collections.abc import Iterator
from copy import deepcopy
from datetime import datetime, timezone
from itertools import count
from math import floor, log10
from os import PathLike, getpid
from pathlib import Path
from traceback import format_exception
from types import TracebackType
from typing import (
    Any,
    Generic,
    Literal,
    overload,
)

from cordage.exceptions import CordageError, ManifestLoadError
from cordage.manifest import Manifest, load_manifest, manifest_path
from cordage.series_spec import (
    SeriesSpec,
    changing_fields,
    effective_indices,
    iter_trial_updates,
    normalize_series_spec,
    num_trials,
    validate_series_config,
    validate_series_spec,
    validate_trial_indices,
)
from cordage.settings import Settings
from cordage.type_defs import ConfigClass, Status, TrialIndices
from cordage.utils.log import logger
from cordage.utils.provenance import Origin, ProvenanceMap
from cordage.utils.serialization import from_dict
from cordage.utils.type_resolution import config_output_dir_type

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


class Experiment(Generic[ConfigClass]):
    # Non-singular trials leave warnings to their series.
    warn_overlaps: bool = True

    def __init__(
        self,
        manifest: Manifest | None = None,
        /,
        config_cls: type[ConfigClass] | None = None,
        **manifest_fields,
    ) -> None:
        if manifest is not None:
            if manifest_fields:
                msg = "Pass either a Manifest or keyword arguments, not both."
                raise TypeError(msg)
            self.manifest = manifest
        else:
            self.manifest = Manifest(**manifest_fields)

        self.config_cls: type[ConfigClass] | None = config_cls
        self.log_handlers: list[tuple[logging.Logger, logging.Handler]] = []

    @property
    def annotations(self) -> dict:
        """Annotations are stored on the record itself."""
        return self.manifest.annotations

    @annotations.setter
    def annotations(self, value: dict) -> None:
        self.manifest.annotations = value

    @property
    def settings(self) -> Settings:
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

    def set_output_dir(self, path: Path) -> None:
        self.manifest.output_dir = path

    @property
    def manifest_path(self) -> Path:
        return manifest_path(self.output_dir)

    def save_manifest(self) -> None:
        self.manifest.save_manifest()

    def save_annotations(self) -> None:
        self.manifest.save_annotations()

    def save(self) -> None:
        """Persist both halves of the record (manifest first)."""
        self.manifest.save()

    def __repr__(self) -> str:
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

    def has_status(self, *status: Status) -> bool:
        return len(status) == 0 or self.status in status

    @property
    def result(self) -> Any:
        return self.manifest.result

    def start(self) -> None:
        """Start the execution of an experiment.

        Set start time, create output directory, register the run, and
        attach logging.
        """
        if self.config_cls is None:
            msg = (
                f"Cannot start a {type(self).__name__} without a configuration "
                "class. Pass a dataclass-annotated function or `config_cls`."
            )
            raise CordageError(msg)

        if self.status.has_started:
            msg = f"{type(self).__name__} has already been started."
            raise CordageError(msg)

        self.manifest.start_time = datetime.now(timezone.utc).astimezone()
        self.manifest.status = Status.RUNNING
        self.manifest.additional_info["process_id"] = getpid()
        self._create_output_dir()
        self._setup_logging()
        self.manifest.provenance.check_overlaps(
            error=self.settings.overlap_error, warn=self.warn_overlaps
        )
        self.save()

    def end(self, status: Status) -> None:
        """End the execution of an experiment.

        Write manifest, close logs, etc.
        """
        self.manifest.end_time = datetime.now(timezone.utc).astimezone()
        self.manifest.status = status
        self.save()
        self._teardown_logging()

    def handle_exception(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        traceback_string = "".join(format_exception(exc_type, value=exc_value, tb=traceback))

        if exc_type is not None and exc_value is not None:
            logger.exception("", exc_info=(exc_type, exc_value, traceback))
        else:
            # `__exit__` only routes here with a live exception;
            # this means it was called with bad arguments.
            logger.error("handle_exception called without an exception")

        self.manifest.additional_info["exception"] = {
            "short": repr(exc_value),
            "traceback": traceback_string,
        }

    def _create_output_dir(self) -> Path:
        if self.manifest.output_dir is not None:
            self.manifest.output_dir.mkdir(parents=True, exist_ok=True)
            self.set_output_dir(self.manifest.output_dir)
            return self.manifest.output_dir

        tried_paths: set[Path] = set()

        for i in count(1):
            suffix = "" if i == 1 else f"_{i}"
            path = self.settings.base_output_dir / self.settings.output_dir_format.format(
                **self.manifest.__dict__,
                collision_suffix=suffix,
            )

            if path in tried_paths:
                # suffix was already tried: assume that further tries
                # won't resolve this collision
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

        # `count(1)` never terminates, so this is unreachable; it exists
        # to make the return type explicit to type checkers.
        msg = "Could not create output directory."
        raise RuntimeError(msg)  # pragma: no cover

    def _setup_logging(self) -> None:
        """Attach stream/file handlers for this run.

        Cordage's own messages go to the ``cordage`` logger (which does
        not propagate to the root logger). The user's logs go to the
        root logger; if ``capture_user_logs`` is enabled (the default),
        matching handlers are attached to the root logger as well, so
        user logs land in the console (top-level runs only, and only if
        the root logger has no handlers of its own) and in the
        experiment's log file.

        All handlers are tracked on the experiment and removed again in
        ``_teardown_logging``.
        """
        cordage_logger = logging.getLogger("cordage")
        cordage_logger.propagate = False
        if cordage_logger.level == logging.NOTSET:
            cordage_logger.setLevel(logging.INFO)

        if not self.settings.logging_use:
            return

        # in this case, a StreamHandler was set up by the series
        is_toplevel = self.parent_dir is None

        handlers: list[tuple[logging.Logger, logging.Handler]] = []

        def attach(logger: logging.Logger, handler: logging.Handler) -> None:
            logger.addHandler(handler)
            handlers.append((logger, handler))

        # cordage's own logger: stream (top-level runs only) + file
        if self.settings.logging_to_stream and is_toplevel:
            attach(cordage_logger, _make_stream_handler())

        if self.settings.logging_to_file:
            attach(cordage_logger, _make_file_handler(self.log_path))

        # the user's (root) logger: file always, stream only if root is
        # unconfigured
        if self.settings.capture_user_logs:
            root = logging.getLogger()
            root_had_handlers = bool(root.handlers)

            if self.settings.logging_to_file:
                attach(root, _make_file_handler(self.log_path))

            if not root_had_handlers and self.settings.logging_to_stream and is_toplevel:
                attach(root, _make_stream_handler())

        self.log_handlers = self.log_handlers + handlers

    def _teardown_logging(self) -> None:
        for log, handler in self.log_handlers:
            handler.close()
            log.removeHandler(handler)
        self.log_handlers.clear()

    def __enter__(self) -> "Experiment":
        self.start()
        logger.info("%s '%s' started.", self.__class__.__name__, str(self.output_dir))
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool | None:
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

    def load_data(self) -> "Experiment":
        """Synchronize to existing output directory."""
        if self.manifest.output_dir is None:
            msg = f"Cannot synchronize a {self.__class__.__name__} which has no `output_dir`."
            raise RuntimeError(msg)

        if self.manifest.output_dir.exists():
            manifest = load_manifest(self.manifest.output_dir)

            if not isinstance(self.manifest.configuration, dict):
                manifest.configuration = from_dict(
                    type(self.manifest.configuration), manifest.configuration
                )

            self.manifest = manifest
        else:
            logger.warning(
                "Experiment directory (%s) not found. Cannot load the data.",
                str(self.manifest.output_dir),
            )

        return self


class Trial(Experiment[ConfigClass]):
    def __init__(
        self,
        manifest: Manifest | None = None,
        /,
        config: dict[str, Any] | None = None,
        config_cls: type[ConfigClass] | None = None,
        **kw,
    ) -> None:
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

    def start(self) -> None:
        super().start()
        for name, entry in self.manifest.provenance.items():
            source = entry.source_overwritten_by_series
            if source is None:
                continue
            log = logger.warning if source.kind == "cli" else logger.info
            log(
                "Field '%s' from %s is overwritten by the trial config.",
                name,
                source,
            )

    def set_output_dir(self, path: Path) -> None:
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
        series_spec: SeriesSpec = None,
        trial_indices: TrialIndices | None = None,
        config_cls: type[ConfigClass] | None = None,
        **kw,
    ) -> None:
        self.trials = []
        if manifest is not None:
            if len(kw) != 0 or base_config is not None or series_spec is not None:
                msg = (
                    "If a Manifest is provided, `base_config`, `series_spec` "
                    "and additional keywords cannot be set."
                )
                raise TypeError(msg)
            super().__init__(manifest, config_cls=config_cls)
        else:
            series_spec = normalize_series_spec(series_spec)

            super().__init__(
                configuration={
                    "base_config": base_config,
                    "series_spec": series_spec,
                    "trial_indices": trial_indices,
                },
                config_cls=config_cls,
                **kw,
            )

        validate_series_config(self.manifest.configuration)
        validate_series_spec(self.series_spec)
        self.make_all_trials()

        # if the series was loaded from disk, propagate its output
        # dir to the trials (fresh series get it via set_output_dir)
        if self.manifest.output_dir is not None:
            self.set_output_dir(self.manifest.output_dir)

        if not self.is_singular:
            validate_trial_indices(self.manifest.configuration.get("trial_indices"), len(self))

    @property
    def base_config(self) -> dict[str, Any]:
        return self.manifest.configuration["base_config"]

    @property
    def series_spec(self) -> SeriesSpec:
        return self.manifest.configuration["series_spec"]

    @property
    def series_skip(self) -> int:
        skip: int | None = self.manifest.configuration.get("series_skip", None)

        if skip is None:
            return 0
        else:
            return skip

    @property
    def is_singular(self) -> bool:
        return self.series_spec is None

    def set_output_dir(self, path: Path) -> None:
        super().set_output_dir(path)

        if not self.trials:
            return

        if self.is_singular:
            # the single trial represents the series itself
            self.trials[0].manifest.output_dir = path
            return

        if self.settings.zero_pad_trial_output_dir:
            width = floor(log10(len(self.trials))) + 1
            sub_dirs = (str(i).zfill(width) for i in range(1, len(self.trials) + 1))
        else:
            sub_dirs = (str(i) for i in range(1, len(self.trials) + 1))

        for trial, sub_dir in zip(self.trials, sub_dirs, strict=True):
            trial.manifest.output_dir = path / sub_dir

    def __enter__(self) -> "Series":
        for i, trial in enumerate(self.trials, start=1):
            if i <= self.series_skip:
                trial.manifest.status = Status.SKIPPED
            else:
                trial.manifest.status = Status.PENDING

        if not self.is_singular:
            super().__enter__()
        # else: do nothing
        return self

    def __exit__(self, *args, **kw) -> None:
        if not self.is_singular:
            super().__exit__(*args, **kw)
        # else: do nothing

    @overload
    def get_changing_fields(self, sep: Literal[None] = None) -> set[tuple[Any, ...]]: ...

    @overload
    def get_changing_fields(self, sep: str) -> set[str]: ...

    def get_changing_fields(self, sep: str | None = None) -> set[tuple[str, ...]] | set[str]:
        return changing_fields(self.series_spec, sep=sep)

    def get_trial_updates(self) -> Iterator[dict]:
        return iter_trial_updates(self.series_spec)

    def _derive_len(self) -> int:
        return num_trials(self.series_spec)

    def __len__(self) -> int:
        if len(self.trials) != self._derive_len():
            msg = (
                f"Number of existing ({len(self.trials)}) and expected trials "
                f"({self._derive_len()}) do not match."
            )
            raise RuntimeError(msg)

        return len(self.trials)

    def make_trial(self, **kw) -> "Trial[ConfigClass]":
        additional_info = kw.pop("additional_info", None)

        fields_to_update: dict[str, Any] = {
            "output_dir": None,
            "configuration": {},
            "additional_info": {},
            "status": Status.UNKNOWN,
            "parent_dir": None,
            "provenance": ProvenanceMap(self.manifest.provenance),
            **kw,
        }

        trial_manifest = self.manifest.replace(**fields_to_update)

        if additional_info is not None:
            if not isinstance(additional_info, dict):
                msg = f"additional_info must be a dict, got {type(additional_info).__name__}"
                raise TypeError(msg)
            trial_manifest.additional_info.update(additional_info)

        trial = Trial(trial_manifest, config_cls=self.config_cls)
        trial.warn_overlaps = self.series_spec is None
        return trial

    def make_all_trials(self) -> None:
        base_provenance = ProvenanceMap(self.manifest.provenance)
        if self.series_spec is None:
            # single trial experiment
            logger.debug("Configuration yields a single experiment.")
            single_trial = self.make_trial(
                configuration=self.base_config, provenance=ProvenanceMap(base_provenance)
            )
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
                trial = self.make_trial(
                    configuration=deepcopy(self.base_config),
                    additional_info={"trial_index": i},
                    provenance=ProvenanceMap(base_provenance),
                )
                trial.manifest.provenance.merge_source(
                    config=trial.manifest.configuration,
                    update=trial_update,
                    origin=Origin(kind="series"),
                )
                self.trials.append(trial)

    def __iter__(self) -> Iterator[Trial]:
        return iter(self.get_all_trials(include_skipped=False))

    def get_effective_indices(self, *, include_skipped: bool = False) -> list[int]:
        if include_skipped:
            return list(range(1, len(self) + 1))

        entries: TrialIndices | None = self.manifest.configuration.get("trial_indices", None)
        return effective_indices(entries, len(self))

    def get_all_trials(self, *, include_skipped: bool = False) -> Iterator[Trial[ConfigClass]]:
        assert self.trials is not None

        if not self.is_singular:
            for i in self.get_effective_indices(include_skipped=include_skipped):
                yield self.trials[i - 1]

        else:
            assert len(self.trials) == 1
            yield self.trials[0]


def load(
    path: str | PathLike,
    *,
    config_cls: type[ConfigClass] | None = None,
    load_series_trials: bool = True,
) -> Experiment:
    """Load the experiment at `path`.

    `path` may be an experiment directory or a manifest file inside it.
    A directory whose manifest describes a series yields a `Series`
    whose trials are loaded with their manifests; a singular experiment
    yields a `Trial`. Pass `config_cls` to enable `.config` on the
    loaded experiments.

    Raises `cordage.exceptions.ManifestLoadError` if the manifest is
    missing, unreadable, malformed, or inconsistent; the original error
    is available as `__cause__`.
    """
    try:
        manifest = load_manifest(path)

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

        experiment.manifest.load_annotations()
    except (CordageError, ValueError, RuntimeError, OSError) as exc:
        msg = f"Couldn't load '{path}': {exc}"
        raise ManifestLoadError(msg) from exc

    return experiment


def scan(
    results_path: str | PathLike,
    *,
    skip_hidden: bool = True,
    errors: Literal["raise", "warn", "skip"] = "warn",
) -> list[Experiment]:
    """Load all experiments below `results_path`.

    Series claim their subtree, so their member trials are not returned
    separately. Broken manifests are handled according to `errors`:
    `"raise"` aborts on the first failure, `"warn"` logs a warning and
    skips the manifest (the default), `"skip"` silently skips it.
    """
    if errors not in ("raise", "warn", "skip"):
        msg = f"`errors` must be one of 'raise', 'warn', 'skip', got {errors!r}."
        raise ValueError(msg)

    results_path = Path(results_path)

    candidates = [
        p.parent
        for p in results_path.rglob("*/cordage.json")
        if not (
            skip_hidden
            and any(part.startswith(".") for part in (p.relative_to(results_path)).parts)
        )
    ]
    # shallowest first, so a series claims its subtree
    # before its trials
    candidates.sort(key=lambda p: (len(p.parts), str(p)))

    claimed_series: list[Path] = []
    experiments = []

    for path in candidates:
        if any(path == series_dir or series_dir in path.parents for series_dir in claimed_series):
            # an ancestor series already claimed this subtree
            continue

        try:
            experiment = load(path)
        except ManifestLoadError as exc:
            if errors == "raise":
                raise
            if errors == "warn":
                logger.warning("%s", str(exc))
            continue

        if experiment.manifest.is_series:
            claimed_series.append(path)

        experiments.append(experiment)

    return sorted(experiments, key=lambda exp: exp.output_dir)
