"""Records where config field values came from."""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from cordage.exceptions import ConfigConflictError
from cordage.utils.log import logger
from cordage.utils.nested import nested_update

OriginKind = Literal["default", "file", "cli", "series", "generated"]


@dataclass(frozen=True)
class Origin:
    """A source that supplied a config field value."""

    kind: OriginKind
    source: Path | None = None
    sha256: str | None = None

    def __post_init__(self) -> None:
        assert (self.source is None) == (self.kind != "file")

    def __str__(self) -> str:
        if self.kind == "file":
            return f"file:{self.source}"
        return self.kind


@dataclass(frozen=True)
class ProvenanceEntry:
    """The origins of one config field, in supply order."""

    origins: tuple[Origin, ...]

    @property
    def winner(self) -> Origin:
        return self.origins[-1]

    @property
    def is_overlap(self) -> bool:
        return len(self.origins) > 1

    @property
    def source_overwritten_by_series(self) -> Origin | None:
        """The source replaced by a series override, if any."""
        if self.winner.kind != "series":
            return None
        return next(
            (o for o in reversed(self.origins[:-1]) if o.kind != "series"),
            None,
        )


class ProvenanceMap(dict[str, ProvenanceEntry]):
    """Flat map from config field name to its provenance entry."""

    @staticmethod
    def _describe_overlap(name: str, entry: ProvenanceEntry) -> str:
        """Describe one field set by more than one source."""
        sources = [str(origin) for origin in entry.origins]
        return f"'{name}' ({', '.join(sources[:-1])}; winner {sources[-1]})"

    def add(
        self,
        names: Iterable[str],
        origin: Origin,
        *,
        ignore: Collection[str] = (),
    ) -> None:
        """Append one origin to each named field, ignoring some."""
        for name in names:
            if name in ignore:
                continue
            previous = self.get(name)
            recorded = previous.origins if previous is not None else ()
            self[name] = ProvenanceEntry((*recorded, origin))

    def overlaps_summary(self, *, limit: int = 10) -> str:
        """Summarize overlapping fields, showing at most ``limit``."""
        overlaps = [
            (name, entry)
            for name, entry in self.items()
            if entry.is_overlap and entry.winner.kind != "series"
        ]
        if not overlaps:
            return ""

        shown = "; ".join(self._describe_overlap(name, entry) for name, entry in overlaps[:limit])
        hidden = len(overlaps) - limit
        if hidden > 0:
            shown = f"{shown}; and {hidden} more" if shown else f"{len(overlaps)} fields"
        return shown

    def merge_source(
        self,
        config: dict[str, Any],
        update: Mapping[str, Any],
        origin: Origin,
        *,
        ignore: Collection[str] = (),
    ) -> None:
        """Merge a source's values and record their origin."""
        nested_update(config, update)
        self.add(update, origin, ignore=ignore)

    def check_overlaps(self, *, error: bool, warn: bool = False) -> None:
        """Raise or warn about multiply-supplied fields."""
        summary = self.overlaps_summary()
        if not summary:
            return
        message = f"Config fields set by more than one source: {summary}"
        if error:
            raise ConfigConflictError(message)
        if warn:
            logger.warning("%s", message)
