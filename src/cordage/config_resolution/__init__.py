"""Config source merging and default resolution."""

from cordage.config_resolution.defaults import resolve_defaults_with_provenance
from cordage.config_resolution.sources import (
    combine_comments,
    load_config,
    load_configs,
    merge_config,
    record_generated_output_dir,
)

__all__ = [
    "combine_comments",
    "load_config",
    "load_configs",
    "merge_config",
    "record_generated_output_dir",
    "resolve_defaults_with_provenance",
]
