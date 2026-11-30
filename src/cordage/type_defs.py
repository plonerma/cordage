"""Shared type definitions for cordage.

This module is a leaf: it must not import from elsewhere in cordage.
"""

from enum import Enum
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

ConfigClass = TypeVar("ConfigClass", bound="DataclassInstance")

TrialIndicesEntry = tuple[int | None, int | None] | int
TrialIndices = list[TrialIndicesEntry]


class Status(str, Enum):
    UNKNOWN = "unknown"
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    ABORTED = "aborted"
    SKIPPED = "skipped"

    def __str__(self) -> str:
        return self.value

    @property
    def has_started(self) -> bool:
        """Whether the experiment has started (is not pending)."""
        return self not in (self.UNKNOWN, self.PENDING)
