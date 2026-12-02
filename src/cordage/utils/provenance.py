"""Records where config field values came from."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

OriginKind = Literal["default", "file", "cli", "series", "injected"]


@dataclass(frozen=True)
class Origin:
    """A source that supplied a config field value."""

    kind: OriginKind
    source: Path | None = None
    sha256: str | None = None

    def __post_init__(self) -> None:
        assert (self.source is None) == (self.kind != "file")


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


class ProvenanceMap(dict[str, ProvenanceEntry]):
    """Flat map from config field name to its provenance entry."""

    @staticmethod
    def _describe_overlap(name: str, entry: ProvenanceEntry) -> str:
        """Describe one field set by more than one source."""
        sources = [
            str(origin.source) if origin.source is not None else origin.kind
            for origin in entry.origins
        ]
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
        overlaps = [(name, entry) for name, entry in self.items() if entry.is_overlap]
        if not overlaps:
            return ""

        shown = "; ".join(self._describe_overlap(name, entry) for name, entry in overlaps[:limit])
        hidden = len(overlaps) - limit
        if hidden > 0:
            shown = f"{shown}; and {hidden} more" if shown else f"{len(overlaps)} fields"
        return shown
