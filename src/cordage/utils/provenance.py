"""Records where config field values came from."""

from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeAlias

from cordage.exceptions import ConfigConflictError, DecodingError, InvalidValueError
from cordage.utils.field_path import ConfigFieldPath, ConfigFieldPathLike
from cordage.utils.log import logger
from cordage.utils.serialization import to_dict as serialize_value

OriginKind = Literal["default", "file", "cli", "api", "series", "generated", "default-unknown"]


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


NodeKind = Literal["mapping", "sequence", "value"]


@dataclass(frozen=True)
class Captured:
    """A default value that could be captured at resolution time."""

    value: Any


@dataclass(frozen=True)
class Uncaptured:
    """Marker for a default whose value cannot be captured."""


UNCAPTURED = Uncaptured()

DefaultContribution: TypeAlias = Captured | Uncaptured | None


@dataclass
class ProvenanceNode:
    """One node of the provenance tree.

    Mapping nodes hold children by string key; sequence nodes hold a
    dense list of child nodes with None for absent positions. Value
    nodes hold neither. A node keeps its own origins alongside its
    children.
    """

    kind: NodeKind
    origins: tuple[Origin, ...] = ()
    children: dict[str, "ProvenanceNode"] = field(default_factory=dict)
    elements: list["ProvenanceNode | None"] = field(default_factory=list)
    default: DefaultContribution = None

    @classmethod
    def mapping(
        cls,
        *,
        origins: tuple[Origin, ...] = (),
        children: Mapping[str, "ProvenanceNode"] | None = None,
        default: DefaultContribution = None,
    ) -> "ProvenanceNode":
        """Build a mapping node with string-keyed children."""
        return cls(
            kind="mapping",
            origins=origins,
            children=dict(children) if children is not None else {},
            default=default,
        )

    @classmethod
    def sequence(
        cls,
        *,
        origins: tuple[Origin, ...] = (),
        elements: Collection["ProvenanceNode | None"] | None = None,
        default: DefaultContribution = None,
    ) -> "ProvenanceNode":
        """Build a sequence node with positional children."""
        return cls(
            kind="sequence",
            origins=origins,
            elements=list(elements) if elements is not None else [],
            default=default,
        )

    @classmethod
    def value(
        cls,
        *,
        origins: tuple[Origin, ...] = (),
        default: DefaultContribution = None,
    ) -> "ProvenanceNode":
        """Build a value node (a scalar or an unordered container)."""
        return cls(kind="value", origins=origins, default=default)

    @property
    def winner(self) -> Origin | None:
        """The most recently supplied origin, if any."""
        return self.origins[-1] if self.origins else None

    @property
    def is_overlap(self) -> bool:
        """Whether the node was supplied by more than one source."""
        return len(self.origins) > 1

    def source_overwritten_by_series(self) -> Origin | None:
        """Return the source replaced by a series override."""
        winner = self.winner
        if winner is None or winner.kind != "series":
            return None
        return next(
            (origin for origin in reversed(self.origins[:-1]) if origin.kind != "series"),
            None,
        )

    def _child(self, token: str | int) -> "ProvenanceNode | None":
        """Return the child at one path token, or None when absent."""
        if isinstance(token, str):
            return self.children.get(token) if self.kind == "mapping" else None
        if self.kind != "sequence" or token < 0 or token >= len(self.elements):
            return None
        return self.elements[token]

    def get(self, path: ConfigFieldPathLike) -> "ProvenanceNode | None":
        """Navigate to an explicit node; return None when absent."""
        node: ProvenanceNode | None = self
        for token in ConfigFieldPath(path):
            if node is None:
                return None
            node = node._child(token)
        return node

    def __getitem__(self, path: ConfigFieldPathLike) -> "ProvenanceNode":
        """Navigate to an explicit node; raise KeyError when absent."""
        node = self.get(path)
        if node is None:
            msg = f"No provenance node at {ConfigFieldPath(path).format()!r}."
            raise KeyError(msg)
        return node

    def nodes(self) -> Iterator[tuple[ConfigFieldPath, "ProvenanceNode"]]:
        """Yield (path, node) pairs, root first."""
        return self._walk(ConfigFieldPath(()))

    def _walk(self, path: ConfigFieldPath) -> Iterator[tuple[ConfigFieldPath, "ProvenanceNode"]]:
        yield path, self
        for key in sorted(self.children):
            yield from self.children[key]._walk(ConfigFieldPath((*path, key)))
        for index, element in enumerate(self.elements):
            if element is not None:
                yield from element._walk(ConfigFieldPath((*path, index)))

    def clear_subtree(self) -> None:
        """Drop descendants, keeping this node's origins and default."""
        self.children.clear()
        self.elements.clear()

    def prune(self, path: ConfigFieldPathLike) -> None:
        """Remove the node at path; absent paths are ignored."""
        tokens = ConfigFieldPath(path)
        if not tokens:
            msg = "Cannot prune the provenance tree root."
            raise InvalidValueError(msg)
        parent = self.get(tokens[:-1])
        if parent is None:
            return
        token = tokens[-1]
        if isinstance(token, str) and parent.kind == "mapping":
            parent.children.pop(token, None)
        elif (
            isinstance(token, int)
            and parent.kind == "sequence"
            and 0 <= token < len(parent.elements)
        ):
            parent.elements[token] = None

    def copy(self) -> "ProvenanceNode":
        """Return a deep copy; default payloads are shared."""
        return ProvenanceNode(
            kind=self.kind,
            origins=self.origins,
            children={key: child.copy() for key, child in self.children.items()},
            elements=[
                element.copy() if element is not None else None for element in self.elements
            ],
            default=self.default,
        )

    @staticmethod
    def _skeleton(value: Any) -> "ProvenanceNode":
        """Build a node shape without origins for a supplied value."""
        if isinstance(value, Mapping):
            children = {
                key: ProvenanceNode._skeleton(item)
                for key, item in value.items()
                if isinstance(key, str)
            }
            return ProvenanceNode.mapping(children=children)
        if isinstance(value, (list, tuple)):
            elements = [ProvenanceNode._skeleton(item) for item in value]
            return ProvenanceNode.sequence(elements=elements)
        return ProvenanceNode.value()

    def assign_source(
        self,
        path: ConfigFieldPathLike,
        value: Any,
        origin: Origin,
    ) -> None:
        """Apply one structural path update from a source."""
        tokens = ConfigFieldPath(path)
        if not tokens:
            msg = "Cannot assign the provenance tree root."
            raise InvalidValueError(msg)
        if origin.kind in ("default", "default-unknown"):
            msg = "Default origins must be assigned with assign_default()."
            raise InvalidValueError(msg)
        node = self
        for token in tokens[:-1]:
            if isinstance(token, str):
                if node.kind != "mapping":
                    msg = f"Cannot navigate {token!r} on a {node.kind} provenance node."
                    raise ConfigConflictError(msg)
                child = node.children.get(token)
                if child is None:
                    child = ProvenanceNode.mapping()
                    node.children[token] = child
                node = child
            else:
                if node.kind != "sequence" or token < 0 or token >= len(node.elements):
                    msg = f"Invalid sequence index {token} in a provenance path."
                    raise ConfigConflictError(msg)
                child = node.elements[token]
                if child is None:
                    msg = f"Sequence index {token} has no node."
                    raise ConfigConflictError(msg)
                node = child
        self._assign_value(node, tokens[-1], value, origin)

    def _assign_value(
        self,
        node: "ProvenanceNode",
        token: str | int,
        value: Any,
        origin: Origin,
    ) -> None:
        """Assign a value at one path token."""
        if isinstance(token, str):
            if node.kind != "mapping":
                msg = f"Cannot assign mapping key {token!r} on a {node.kind} node."
                raise ConfigConflictError(msg)
            child = node.children.get(token)
            if child is None:
                child = ProvenanceNode.mapping()
                node.children[token] = child
            self._assign_whole(child, value, origin)
            return
        if node.kind != "sequence" or token < 0 or token >= len(node.elements):
            msg = f"Invalid sequence index {token} in a provenance path."
            raise ConfigConflictError(msg)
        element = node.elements[token]
        if element is None:
            msg = f"Sequence index {token} has no node."
            raise ConfigConflictError(msg)
        self._assign_whole(element, value, origin)

    def _assign_whole(
        self,
        node: "ProvenanceNode",
        value: Any,
        origin: Origin,
    ) -> None:
        """Merge or replace a whole value at an existing node."""
        node.default = None
        if isinstance(value, Mapping):
            if node.kind != "mapping":
                node.kind = "mapping"
                node.elements.clear()
            if value:
                for key, item in value.items():
                    if isinstance(key, str):
                        self._assign_value(node, key, item, origin)
                return
        node.origins += (origin,)
        node.clear_subtree()
        if isinstance(value, Mapping):
            node.kind = "mapping"
        elif isinstance(value, (list, tuple)):
            node.kind = "sequence"
            node.elements = [ProvenanceNode._skeleton(item) for item in value]
        else:
            node.kind = "value"

    def apply_source(
        self,
        updates: Iterable[tuple[ConfigFieldPathLike, Any]],
        origin: Origin,
    ) -> None:
        """Apply one source's updates, rejecting overlapping paths."""
        items = [(ConfigFieldPath(path), value) for path, value in updates]
        for index, (path, _) in enumerate(items):
            for other, _ in items[index + 1 :]:
                if path == other or path[: len(other)] == other or other[: len(path)] == path:
                    msg = (
                        f"Config paths {path.format()!r} and {other.format()!r} "
                        "conflict within one source."
                    )
                    raise ConfigConflictError(msg)
        for path, value in items:
            self.assign_source(path, value, origin)

    def _default_target(self, tokens: ConfigFieldPath) -> "ProvenanceNode | None":
        """Navigate to a default node, creating mapping nodes."""
        node = self
        for token in tokens:
            if isinstance(token, str):
                if node.kind != "mapping":
                    return None
                child = node.children.get(token)
                if child is None:
                    child = ProvenanceNode.mapping()
                    node.children[token] = child
                node = child
            else:
                if node.kind != "sequence" or token < 0 or token >= len(node.elements):
                    return None
                child = node.elements[token]
                if child is None:
                    return None
                node = child
        return node

    def assign_default(self, path: ConfigFieldPathLike, value: Any) -> bool:
        """Attach a default payload; return whether it was recorded."""
        tokens = ConfigFieldPath(path)
        if not tokens:
            msg = "Cannot assign a default to the provenance tree root."
            raise InvalidValueError(msg)
        node = self._default_target(tokens)
        if node is None or node.origins or node.default is not None:
            return False
        node.default = UNCAPTURED if value is UNCAPTURED else Captured(value)
        return True


class ProvenanceMap(dict[ConfigFieldPath, ProvenanceEntry]):
    """Flat map from config field path to its provenance entry."""

    def __getitem__(self, key: ConfigFieldPathLike) -> ProvenanceEntry:
        return super().__getitem__(ConfigFieldPath(key))

    @staticmethod
    def paths_overlap(a: ConfigFieldPath, b: ConfigFieldPath) -> bool:
        """True if either path is a prefix of the other."""
        return a[: len(b)] == b or b[: len(a)] == a

    @staticmethod
    def _describe_overlap(name: ConfigFieldPath, entry: ProvenanceEntry) -> str:
        """Describe one field set by more than one source."""
        sources = [str(origin) for origin in entry.origins]
        return f"'{name}' ({', '.join(sources[:-1])}; winner {sources[-1]})"

    def add(
        self,
        path: ConfigFieldPathLike,
        origin: Origin,
        *,
        ignore: Collection[str] = (),
    ) -> None:
        """Append an origin to a path, pruning conflicting paths."""
        path = ConfigFieldPath(path)
        if path[0] in ignore:
            return

        origins: tuple[Origin, ...]

        if path in self:
            origins = (*self[path].origins, origin)

        else:
            pruned_subtree = [key for key in self if key != path and self.paths_overlap(key, path)]

            for key in pruned_subtree:
                del self[key]

            origins = (origin,)

        self[path] = ProvenanceEntry(origins)

    def add_default_origin(self, path: ConfigFieldPathLike, *, unknown: bool = False) -> bool:
        """Set a default origin unless a related path is set.

        Return whether it was recorded.
        """
        candidate = ConfigFieldPath(path)
        # Existing parent covers subtree -> no child default used.
        # Existing child specifies nested value -> no parent default.
        if any(self.paths_overlap(key, candidate) for key in self):
            return False
        kind: OriginKind = "default-unknown" if unknown else "default"
        self.add(candidate, Origin(kind=kind))
        return True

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

    def apply_source(
        self,
        *,
        config: dict[str, Any],
        update: Mapping[str, Any],
        origin: Origin,
        ignore: Collection[str] = (),
        prefix: ConfigFieldPathLike = (),
    ) -> dict[str, Any]:
        """Merge a source's values and record their origin."""

        for k, v in update.items():
            name = ConfigFieldPath((*prefix, k))
            if isinstance(v, Mapping):
                if not isinstance(config.get(k), dict):
                    config[k] = {}
                self.apply_source(
                    config=config[k],
                    update=v,
                    origin=origin,
                    ignore=ignore,
                    prefix=name,
                )
            else:
                # Change value and track provenance
                config[k] = v
                self.add(name, origin, ignore=ignore)

        return config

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
