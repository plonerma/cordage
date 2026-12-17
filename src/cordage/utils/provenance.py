"""Records where config field values came from."""

from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeAlias, get_args

from cordage.exceptions import ConfigConflictError, DecodingError, InvalidValueError
from cordage.utils.field_path import ConfigFieldPath, ConfigFieldPathLike
from cordage.utils.log import logger
from cordage.utils.serialization import to_dict as serialize_value

OriginKind = Literal["default", "file", "cli", "api", "series", "generated"]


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

    def to_dict(self) -> dict[str, Any]:
        """Serialize one origin, converting its path to a string."""
        return {
            "kind": self.kind,
            "source": str(self.source) if self.source is not None else None,
            "sha256": self.sha256,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "Origin":
        """Rebuild and validate one origin."""
        if not isinstance(data, Mapping):
            msg = "An origin must be an object."
            raise DecodingError(msg)
        kind = data.get("kind")
        if kind not in get_args(OriginKind):
            msg = f"Invalid origin kind: {kind!r}."
            raise DecodingError(msg)
        source = data.get("source")
        if source is not None and not isinstance(source, str):
            msg = f"Invalid origin source: {source!r}."
            raise DecodingError(msg)
        sha256 = data.get("sha256")
        if sha256 is not None and not isinstance(sha256, str):
            msg = f"Invalid origin sha256: {sha256!r}."
            raise DecodingError(msg)
        try:
            return cls(
                kind=kind,
                source=Path(source) if source is not None else None,
                sha256=sha256,
            )
        except AssertionError as exc:
            msg = f"Invalid origin record: {data!r}."
            raise DecodingError(msg) from exc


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

    Children are keyed by string for mapping nodes and by non-negative
    index for sequence nodes; absent positions are simply missing. Value
    nodes have no children. A node keeps its own origins alongside its
    children.
    """

    kind: NodeKind
    origins: tuple[Origin, ...] = ()
    children: dict[str | int, "ProvenanceNode"] = field(default_factory=dict)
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
        children: Mapping[int, "ProvenanceNode"] | None = None,
        default: DefaultContribution = None,
    ) -> "ProvenanceNode":
        """Build a sequence node with sparse index-keyed children."""
        return cls(
            kind="sequence",
            origins=origins,
            children=dict(children) if children is not None else {},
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

    def _child(self, token: str | int, *, create: bool = False) -> "ProvenanceNode | None":
        """Return one child, creating a mapping node on request."""
        if isinstance(token, str):
            if self.kind != "mapping":
                return None
            child = self.children.get(token)
            if child is None and create:
                child = ProvenanceNode.mapping()
                self.children[token] = child
            return child
        if self.kind != "sequence" or token < 0:
            return None
        return self.children.get(token)

    def _require_child(self, token: str | int) -> "ProvenanceNode":
        """Navigate one token, creating nodes; raise when absent."""
        child = self._child(token, create=True)
        if child is None:
            if isinstance(token, int):
                msg = f"Invalid sequence index {token} in a provenance path."
            else:
                msg = f"Cannot navigate {token!r} on a {self.kind} provenance node."
            raise ConfigConflictError(msg)
        return child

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

    def clear_subtree(self) -> None:
        """Drop descendants, keeping this node's origins and default."""
        self.children.clear()

    def copy(self) -> "ProvenanceNode":
        """Return a deep copy; default payloads are shared."""
        return ProvenanceNode(
            kind=self.kind,
            origins=self.origins,
            children={key: child.copy() for key, child in self.children.items()},
            default=self.default,
        )

    @staticmethod
    def _build_empty_tree(value: Any) -> "ProvenanceNode":
        """Build an empty node tree mirroring a supplied value."""
        if isinstance(value, Mapping):
            children = {
                key: ProvenanceNode._build_empty_tree(item)
                for key, item in value.items()
                if isinstance(key, str)
            }
            return ProvenanceNode.mapping(children=children)
        if isinstance(value, (list, tuple)):
            children = {
                index: ProvenanceNode._build_empty_tree(item) for index, item in enumerate(value)
            }
            return ProvenanceNode.sequence(children=children)
        return ProvenanceNode.value()

    def assign_source(
        self,
        path: ConfigFieldPathLike,
        value: Any,
        origin: Origin,
        *,
        ignore: Collection[str] = (),
    ) -> None:
        """Apply one structural path update from a source."""
        tokens = ConfigFieldPath(path)
        if not tokens:
            msg = "Cannot assign the provenance tree root."
            raise InvalidValueError(msg)
        if tokens[0] in ignore:
            return
        if origin.kind == "default":
            msg = "Default origins must be assigned with assign_default()."
            raise InvalidValueError(msg)
        node = self
        for token in tokens:
            node = node._require_child(token)
        self._assign_whole(node, value, origin)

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
                node.children.clear()
            if value:
                for key, item in value.items():
                    if isinstance(key, str):
                        self._assign_whole(node._require_child(key), item, origin)
                return
        node.origins += (origin,)
        node.clear_subtree()
        if isinstance(value, Mapping):
            node.kind = "mapping"
        elif isinstance(value, (list, tuple)):
            node.kind = "sequence"
            node.children = {
                index: ProvenanceNode._build_empty_tree(item) for index, item in enumerate(value)
            }
        else:
            node.kind = "value"

    def apply_source(
        self,
        updates: Iterable[tuple[ConfigFieldPathLike, Any]],
        origin: Origin,
        *,
        ignore: Collection[str] = (),
    ) -> None:
        """Apply one source's updates, rejecting overlapping paths."""
        items = [
            (ConfigFieldPath(path), value)
            for path, value in updates
            if ConfigFieldPath(path)[0] not in ignore
        ]
        for index, (path, _) in enumerate(items):
            for other, _ in items[index + 1 :]:
                if path == other or path[: len(other)] == other or other[: len(path)] == path:
                    msg = (
                        f"Config paths {path.format()!r} and {other.format()!r} "
                        "conflict within one source."
                    )
                    raise ConfigConflictError(msg)
        for path, value in items:
            self.assign_source(path, value, origin, ignore=ignore)

    def _default_target(self, tokens: ConfigFieldPath) -> "ProvenanceNode | None":
        """Navigate to a default node, creating mapping nodes."""
        node = self
        for token in tokens:
            node = node._child(token, create=True)
            if node is None:
                return None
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

    def to_dict(self) -> dict[str, Any]:
        """Serialize the node tree to nested JSON data."""
        data: dict[str, Any] = {
            "kind": self.kind,
            "origins": [origin.to_dict() for origin in self.origins],
        }
        if self.kind == "mapping":
            data["children"] = {
                key: child.to_dict() for key, child in sorted(self.children.items())
            }
        elif self.kind == "sequence":
            data["children"] = {
                str(key): child.to_dict() for key, child in sorted(self.children.items())
            }
        if isinstance(self.default, Captured):
            data["default"] = {"captured": serialize_value(self.default.value)}
        elif isinstance(self.default, Uncaptured):
            data["default"] = {"uncaptured": True}
        return data

    @staticmethod
    def _sequence_key(key: Any) -> int:
        """Parse a sequence child key as a canonical index."""
        if (
            not isinstance(key, str)
            or not key.isascii()
            or not key.isdecimal()
            or str(int(key)) != key
        ):
            msg = f"Invalid sequence child key: {key!r}."
            raise DecodingError(msg)
        return int(key)

    @classmethod
    def from_dict(cls, data: Any) -> "ProvenanceNode":
        """Parse and validate a serialized node tree."""
        if not isinstance(data, Mapping):
            msg = "A provenance node must be an object."
            raise DecodingError(msg)
        kind = data.get("kind")
        if kind not in ("mapping", "sequence", "value"):
            msg = f"Invalid provenance node kind: {kind!r}."
            raise DecodingError(msg)
        origins_data = data.get("origins", [])
        if not isinstance(origins_data, list):
            msg = "Provenance node origins must be an array."
            raise DecodingError(msg)
        origins = tuple(Origin.from_dict(item) for item in origins_data)
        children_data = data.get("children")
        children: dict[str | int, ProvenanceNode] = {}
        if kind == "mapping":
            if children_data is not None and not isinstance(children_data, Mapping):
                msg = "Mapping provenance children must be an object."
                raise DecodingError(msg)
            children = {key: cls.from_dict(item) for key, item in (children_data or {}).items()}
        elif kind == "sequence":
            if children_data is not None and not isinstance(children_data, Mapping):
                msg = "Sequence provenance children must be an object."
                raise DecodingError(msg)
            children = {
                cls._sequence_key(key): cls.from_dict(item)
                for key, item in (children_data or {}).items()
            }
        elif children_data not in (None, {}, []):
            msg = "A value provenance node cannot have children."
            raise DecodingError(msg)
        default: DefaultContribution = None
        default_data = data.get("default")
        if default_data is not None:
            if not isinstance(default_data, Mapping) or len(default_data) != 1:
                msg = f"Invalid provenance default payload: {default_data!r}."
                raise DecodingError(msg)
            if "captured" in default_data:
                default = Captured(default_data["captured"])
            elif default_data.get("uncaptured") is True:
                default = UNCAPTURED
            else:
                msg = f"Invalid provenance default payload: {default_data!r}."
                raise DecodingError(msg)
        return cls(kind=kind, origins=origins, children=children, default=default)

    def recorded_defaults(self) -> Iterator[tuple[ConfigFieldPath, Any]]:
        """Yield recorded default values by path."""
        for path, node in self.nodes():
            if path and isinstance(node.default, Captured):
                yield path, node.default.value

    def unrecorded_defaults(self) -> list[ConfigFieldPath]:
        """Paths whose default value could not be captured."""
        return [path for path, node in self.nodes() if path and node.default is UNCAPTURED]

    def overlaps_summary(self, *, limit: int = 10) -> str:
        """Summarize overlapping fields, showing at most ``limit``."""
        overlaps = [
            (path, node)
            for path, node in self.nodes()
            if node.is_overlap and node.winner is not None and node.winner.kind != "series"
        ]
        if not overlaps:
            return ""
        shown = "; ".join(_describe_overlap(path, node) for path, node in overlaps[:limit])
        hidden = len(overlaps) - limit
        if hidden > 0:
            shown = f"{shown}; and {hidden} more" if shown else f"{len(overlaps)} fields"
        return shown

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


def _describe_overlap(path: ConfigFieldPath, node: ProvenanceNode) -> str:
    """Describe one field set by more than one source."""
    sources = [str(origin) for origin in node.origins]
    return f"'{path}' ({', '.join(sources[:-1])}; winner {sources[-1]})"
