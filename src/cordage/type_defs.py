"""Shared type aliases and TypeVars for cordage.

This module is a leaf: it must not import from elsewhere in cordage.
"""

from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

ConfigClass = TypeVar("ConfigClass", bound="DataclassInstance")

TrialIndicesEntry = tuple[int | None, int | None] | int
TrialIndices = list[TrialIndicesEntry]
