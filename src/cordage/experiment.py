import logging
import shutil
from collections.abc import Iterator
from copy import deepcopy
from datetime import datetime, timezone
from itertools import count
from math import floor, log10
from os import getpid
from pathlib import Path
from traceback import format_exception
from types import TracebackType
from typing import (
    Any,
    Generic,
    Literal,
    TypeVar,
    overload,
)
from uuid import uuid4

from cordage.config_resolution.defaults import resolve_defaults_with_provenance
from cordage.exceptions import CordageError
from cordage.formats import check_reserved_names
from cordage.logging_setup import setup_logging, teardown_logging
from cordage.manifest import Manifest
from cordage.series_spec import (
    SeriesSpec,
    changing_fields,
    effective_indices,
    iter_trial_updates,
    normalize_series_spec,
    num_trials,
    validate_series_spec,
    validate_trial_indices,
)
from cordage.settings import Settings, format_output_dir
from cordage.type_defs import ConfigClass, Status, TrialIndices
from cordage.utils.config_updates import apply_updates
from cordage.utils.flattening import flattened_items
from cordage.utils.log import logger
from cordage.utils.provenance import Origin

ExperimentT = TypeVar("ExperimentT", bound="Experiment[Any]")


class Experiment(Generic[ConfigClass]):
    # Non-singular trials leave warnings to their series.
    warn_overlaps: bool = True

    @staticmethod
    def _record_from_args(
        manifest: Manifest | None, fields: dict[str, Any], message: str
    ) -> Manifest:
        """Resolve manifest-or-fields construction in one place."""
        if manifest is not None:
            if fields:
                raise TypeError(message)
            return manifest
        return Manifest(**fields)

    @classmethod
    def from_manifest(
        cls: type[ExperimentT],
        manifest: Manifest,
        *,
        config_cls: type[ConfigClass] | None = None,
    ) -> ExperimentT:
        """Wrap an existing record with this lifecycle class."""
        return cls(manifest, config_cls=config_cls)

    @classmethod
    def from_fields(
        cls: type[ExperimentT],
        *,
        config_cls: type[ConfigClass] | None = None,
        **fields: Any,
    ) -> ExperimentT:
        """Build a new lifecycle object from manifest fields."""
        return cls(config_cls=config_cls, **fields)

    def __init__(
        self,
        manifest: Manifest | None = None,
        /,
        config_cls: type[ConfigClass] | None = None,
        **manifest_fields,
    ) -> None:
        message = "Pass either a Manifest or keyword arguments, not both."
        self.manifest = self._record_from_args(manifest, manifest_fields, message)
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
        self.manifest.run_id = f"urn:uuid:{uuid4()}"
        self.manifest.status = Status.RUNNING
        self.manifest.additional_info["process_id"] = getpid()
        self._create_output_dir()
        check_reserved_names(self.output_dir, self.settings)
        self._setup_logging()
        try:
            self.manifest.provenance.check_overlaps(
                error=self.settings.overlap_error, warn=self.warn_overlaps
            )
            self.manifest.save()
        except BaseException:
            self._teardown_logging()
            raise

    def end(self, status: Status) -> None:
        """End the execution of an experiment.

        Write manifest, close logs, etc.
        """
        self.manifest.end_time = datetime.now(timezone.utc).astimezone()
        self.manifest.status = status
        try:
            self.manifest.save()
        finally:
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
            path = self.settings.base_output_dir / format_output_dir(
                self.settings.output_dir_format,
                {
                    "function": self.manifest.function,
                    "start_time": self.manifest.start_time,
                    "collision_suffix": suffix,
                },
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
        """Attach this run's handlers; see `cordage.logging_setup`."""
        self.log_handlers = self.log_handlers + setup_logging(
            self.settings,
            log_path=self.log_path,
            is_toplevel=self.parent_dir is None,
        )

    def _teardown_logging(self) -> None:
        teardown_logging(self.log_handlers)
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


class Trial(Experiment[ConfigClass]):
    def __init__(
        self,
        manifest: Manifest | None = None,
        /,
        config: dict[str, Any] | None = None,
        config_cls: type[ConfigClass] | None = None,
        **kw,
    ) -> None:
        message = "If manifest are provided, config and additional keywords can not be set."
        if config is not None or (manifest is None and "configuration" not in kw):
            kw["configuration"] = config
        record = self._record_from_args(manifest, kw, message)
        super().__init__(record, config_cls=config_cls)

    def start(self) -> None:
        super().start()
        for name, node in self.manifest.provenance.walk():
            source = node.overwritten_source()
            if source is None:
                continue
            log = logger.warning if source.kind == "cli" else logger.info
            log(
                "Field '%s' from %s is overwritten by the trial config.",
                name,
                source,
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
        message = (
            "If a Manifest is provided, `base_config`, `series_spec` "
            "and additional keywords cannot be set."
        )
        if manifest is None:
            validate_series_spec(series_spec)
            kw["configuration"] = {
                "base_config": base_config,
                "series_spec": normalize_series_spec(series_spec),
                "trial_indices": trial_indices,
            }
            kw["record_type"] = "series"
        elif base_config is not None or series_spec is not None or kw:
            raise TypeError(message)
        record = self._record_from_args(manifest, kw, message)
        super().__init__(record, config_cls=config_cls)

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
        for trial in self.trials:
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
        trial_manifest = self.manifest.replace_for_trial(**kw)
        trial = Trial(trial_manifest, config_cls=self.config_cls)
        trial.warn_overlaps = self.series_spec is None
        return trial

    def make_all_trials(self) -> None:
        base_provenance = self.manifest.provenance
        if self.series_spec is None:
            # single trial experiment
            logger.debug("Configuration yields a single experiment.")
            single_trial = self.make_trial(
                configuration=self.base_config, provenance=base_provenance.copy()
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
                updates = list(flattened_items(trial_update))
                trial = self.make_trial(
                    configuration=deepcopy(self.base_config),
                    additional_info={"trial_index": i},
                    provenance=base_provenance.copy(),
                )
                apply_updates(trial.manifest.configuration, updates)
                trial.manifest.provenance.record_source_batch(updates, Origin(kind="series"))
                if self.config_cls is not None:
                    resolve_defaults_with_provenance(
                        self.config_cls,
                        trial.manifest.configuration,
                        provenance=trial.manifest.provenance,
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
        if not self.is_singular:
            for i in self.get_effective_indices(include_skipped=include_skipped):
                yield self.trials[i - 1]

        else:
            assert len(self.trials) == 1
            yield self.trials[0]
