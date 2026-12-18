from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from os import PathLike
from pathlib import Path
from typing import Any, ClassVar, Union

from cordage.exceptions import InvalidValueError
from cordage.formats import DEFAULT_OUT, DEFAULT_PREFIX, available_formats
from cordage.run_stack import current_experiment
from cordage.utils.log import logger
from cordage.utils.plain_value_conversion import from_dict as config_from_dict
from cordage.utils.plain_value_conversion import from_file as config_from_file


def resolve_settings(settings: "Settings | PathLike | dict | str | None") -> "Settings":
    """Resolve the effective settings.

    Explicitly passed settings win; otherwise the settings of the
    currently running experiment are inherited (nested runs);
    otherwise the defaults (and the project-specific configuration
    file, if present) are used.
    """
    if settings is not None:
        return Settings.resolve(settings)

    current = current_experiment()
    if current is not None:
        return current.manifest.settings

    return Settings.resolve(None)


SUPPORTED_OUTPUT_DIR_KEYS: tuple[str, ...] = ("function", "start_time", "collision_suffix")


def format_output_dir(output_dir_format: str, values: Mapping[str, Any]) -> str:
    """Expand output_dir_format with the supported placeholders."""
    supported = {key: values[key] for key in SUPPORTED_OUTPUT_DIR_KEYS if key in values}
    try:
        return output_dir_format.format(**supported)
    except KeyError as exc:
        key = exc.args[0]
        msg = (
            f"Placeholder {key!r} is not supported in output_dir_format. "
            f"Supported placeholders: {', '.join(SUPPORTED_OUTPUT_DIR_KEYS)}."
        )
        raise InvalidValueError(msg) from exc
    except (ValueError, IndexError, AttributeError) as exc:
        msg = f"Invalid output_dir_format {output_dir_format!r}: {exc}"
        raise InvalidValueError(msg) from exc


@dataclass
class Settings:
    """Holds the configuration for cordage."""

    PROJECT_SPECIFIC_CONFIG_PATH: ClassVar[Path] = Path("./cordage_configuration.json")

    base_output_dir: Path = Path("results")

    output_dir_format: str = "{start_time:%Y-%m}/{start_time:%Y-%m-%d_%H-%M-%S}{collision_suffix}"

    overwrite_existing: bool = False

    zero_pad_trial_output_dir: bool = False

    _series_spec_key: str = "__series__"
    _trial_indices_key: str = "__series-trial-indices"
    _experiment_comment_key: str = "__cordage-comment__"

    strict_mode: bool = True

    overlap_error: bool = False

    config_only: bool = False

    out: str = DEFAULT_OUT
    # None selects the format default (cordage.json / manifest.json).
    manifest_name: str | None = None
    prefix: str = DEFAULT_PREFIX
    result_max_inline_bytes: int = 65536

    # Determines the logging behavior
    logging_use: bool = True
    logging_to_stream: bool = True
    logging_to_file: bool = True
    logging_filename: str = "cordage.log"
    capture_user_logs: bool = True

    # Determines the names of the parameters in the function to be
    # called by cordage.
    param_name_config: str = "config"
    param_name_output_dir: str = "output_dir"
    param_name_trial_object: str = "cordage_trial"

    def __post_init__(self) -> None:
        self.validate_format_strings()

    def reserved_keys(self) -> tuple[str, ...]:
        """Return the config keys reserved by this settings object."""
        return (
            self._series_spec_key,
            self._trial_indices_key,
            self._experiment_comment_key,
            self.param_name_output_dir,
        )

    def provenance_ignored_keys(self) -> tuple[str, ...]:
        """Reserved keys left out of provenance."""
        return tuple(key for key in self.reserved_keys() if key != self.param_name_output_dir)

    def validate_format_strings(self) -> None:
        if self.result_max_inline_bytes < 0:
            msg = "result_max_inline_bytes must not be negative."
            raise InvalidValueError(msg)
        if self.out not in available_formats():
            msg = f"Unknown output format {self.out!r}."
            raise InvalidValueError(msg)

        dummy_time = datetime.now(timezone.utc).astimezone()

        format_output_dir(
            self.output_dir_format,
            {
                "function": "some_function",
                "collision_suffix": "_2",
                "start_time": dummy_time,
            },
        )

    @classmethod
    def resolve(cls, settings: Union[str, PathLike, dict, "Settings", None]) -> "Settings":
        # Dictionary: create configuration based on these values
        if isinstance(settings, dict):
            logger.debug("Creating settings from dictionary.")
            return config_from_dict(cls, settings)

        # Path: load configuration file from this path
        elif isinstance(settings, str | Path):
            settings = Path(settings)
            if not settings.exists():
                msg = f"Given cordage configuration path ({settings}) does not exist."
                raise FileNotFoundError(msg)

            logger.debug("Loading settings from file (%s).", settings)
            return config_from_file(cls, settings)

        # Settings object
        elif isinstance(settings, cls):
            return settings

        # None: look for files
        elif settings is None:
            # Go through config file order

            # Check if a project specific configuration file exists
            if cls.PROJECT_SPECIFIC_CONFIG_PATH.exists():
                logger.debug(
                    "Loading project specific settings (%s).",
                    cls.PROJECT_SPECIFIC_CONFIG_PATH,
                )
                return config_from_file(cls, cls.PROJECT_SPECIFIC_CONFIG_PATH)

            # Use the default values
            else:
                logger.info(
                    "No cordage configuration given. Using default values. Use a project specific "
                    "(%s) to change the behavior.",
                    cls.PROJECT_SPECIFIC_CONFIG_PATH,
                )
            return cls()
        else:
            msg = "`settings` must be one of str, PathLike, dict, cordage.Settings, None"
            raise TypeError(msg)
