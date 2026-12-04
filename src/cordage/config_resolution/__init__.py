"""Config source merging and default resolution."""

from cordage.config_resolution.defaults import resolve_defaults_with_provenance
from cordage.config_resolution.sources import (
    ConfigSource,
    MergedConfig,
    join_comments,
    load_config,
    load_config_sources,
    merge_config_sources,
    record_generated_output_dir,
    validate_config_files,
)

__all__ = [
    "ConfigSource",
    "MergedConfig",
    "join_comments",
    "load_config",
    "load_config_sources",
    "merge_config_sources",
    "record_generated_output_dir",
    "resolve_defaults_with_provenance",
    "validate_config_files",
]
