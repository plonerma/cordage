"""Records where config field values came from."""

from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from os import PathLike, fspath
from pathlib import Path
from typing import Any, Literal, TypeAlias, get_args

from cordage.exceptions import ConfigConflictError, DecodingError, InvalidValueError
from cordage.utils.field_path import ConfigFieldPath, ConfigFieldPathLike
from cordage.utils.log import logger
from cordage.utils.plain_value_conversion import to_dict as serialize_value

OriginKind = Literal["default", "file", "cli", "api", "series", "generated"]
DefaultMechanism = Literal["literal", "factory", "initvar"]


def _details_error(kind: OriginKind, details: Mapping[str, Any]) -> str | None:
    """Return a details error, or None when details are valid."""
    if kind == "file":
        if set(details) - {"source", "sha256"}:
            return (
                f"Unexpected file origin details: {sorted(set(details) - {'source', 'sha256'})}."
            )
        source = details.get("source")
        if not isinstance(source, str) or not source:
            return f"Invalid file origin source: {source!r}."
        sha256 = details.get("sha256")
        if sha256 is not None and not isinstance(sha256, str):
            return f"Invalid file origin sha256: {sha256!r}."
        return None
    if kind == "default":
        if set(details) - {"class", "field", "mechanism"}:
            extra = sorted(set(details) - {"class", "field", "mechanism"})
            return f"Unexpected default origin details: {extra}."
        for name in ("class", "field"):
            if not isinstance(details.get(name), str) or not details[name]:
                return f"Invalid default origin {name}: {details.get(name)!r}."
        mechanism = details.get("mechanism")
        if mechanism is not None and mechanism not in get_args(DefaultMechanism):
            return f"Invalid default origin mechanism: {mechanism!r}."
        return None
    if details:
        return f"An origin of kind {kind!r} cannot have details."
    return None


@dataclass(frozen=True)
class Origin:
    """A source that supplied a config field value."""

    kind: OriginKind
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        assert self.kind in get_args(OriginKind)
        error = _details_error(self.kind, self.details)
        assert error is None, error

    @classmethod
    def file(cls, source: Path | str | PathLike[str], *, sha256: str | None = None) -> "Origin":
        """Build a file origin from a path and an optional hash."""
        return cls(kind="file", details={"source": str(fspath(source)), "sha256": sha256})

    @classmethod
    def default(
        cls,
        declaring_cls: type[Any],
        field_name: str,
        mechanism: DefaultMechanism | None = None,
    ) -> "Origin":
        """Build the origin of a dataclass field's default."""
        details: dict[str, Any] = {
            "class": f"{declaring_cls.__module__}.{declaring_cls.__qualname__}",
            "field": field_name,
        }
        if mechanism is not None:
            details["mechanism"] = mechanism
        return cls(kind="default", details=details)

    def with_sha256(self, sha256: str) -> "Origin":
        """Return a copy of a file origin with its hash filled in."""
        assert self.kind == "file"
        return Origin(kind="file", details={**self.details, "sha256": sha256})

    def __str__(self) -> str:
        if self.kind == "file":
            return f"file:{self.details['source']}"
        if self.kind == "default":
            mechanism = self.details.get("mechanism")
            suffix = f" ({mechanism})" if mechanism is not None else ""
            return f"default:{self.details['class']}.{self.details['field']}{suffix}"
        return self.kind

    def to_dict(self) -> dict[str, Any]:
        """Serialize one origin as a kind and its per-kind details."""
        return {"kind": self.kind, "details": dict(self.details)}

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
        details = data.get("details")
        if not isinstance(details, Mapping):
            msg = f"Invalid origin details: {details!r}."
            raise DecodingError(msg)
        error = _details_error(kind, details)
        if error is not None:
            raise DecodingError(error)
        return cls(kind=kind, details=dict(details))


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

    def __post_init__(self) -> None:
        """Copy the child map so callers keep ownership."""
        self.children = dict(self.children or {})

    @classmethod
    def mapping(cls, **kw: Any) -> "ProvenanceNode":
        """Build a mapping node with string-keyed children."""
        return cls(kind="mapping", **kw)

    @classmethod
    def sequence(cls, **kw: Any) -> "ProvenanceNode":
        """Build a sequence node with sparse index-keyed children."""
        return cls(kind="sequence", **kw)

    @classmethod
    def value(cls, **kw: Any) -> "ProvenanceNode":
        """Build a value node (a scalar or an unordered container)."""
        return cls(kind="value", **kw)

    @property
    def last_origin(self) -> Origin | None:
        """The most recently supplied origin, if any."""
        return self.origins[-1] if self.origins else None

    @property
    def has_multiple_origins(self) -> bool:
        """Whether the node was supplied by more than one source."""
        return len(self.origins) > 1

    def overwritten_source(self) -> Origin | None:
        """Return the source replaced by a series override."""
        last = self.last_origin
        if last is None or last.kind != "series":
            return None
        return next(
            (origin for origin in reversed(self.origins[:-1]) if origin.kind != "series"),
            None,
        )

    def node_at(self, path: ConfigFieldPathLike) -> "ProvenanceNode | None":
        """Navigate to an explicit node; return None when absent."""
        node: ProvenanceNode | None = self
        for token in ConfigFieldPath(path):
            if node is None:
                return None
            node = node._child(token)
        return node

    def __getitem__(self, path: ConfigFieldPathLike) -> "ProvenanceNode":
        """Navigate to an explicit node; raise KeyError when absent."""
        node = self.node_at(path)
        if node is None:
            msg = f"No provenance node at {ConfigFieldPath(path).format()!r}."
            raise KeyError(msg)
        return node

    def walk(
        self, prefix: ConfigFieldPath | None = None
    ) -> Iterator[tuple[ConfigFieldPath, "ProvenanceNode"]]:
        """Yield (path, node) pairs, root first."""
        if prefix is None:
            prefix = ConfigFieldPath(())
        yield prefix, self
        for key in sorted(self.children):
            yield from self.children[key].walk(ConfigFieldPath((*prefix, key)))

    def recorded_defaults(self) -> Iterator[tuple[ConfigFieldPath, Any]]:
        """Yield recorded default values by path."""
        for path, node in self.walk():
            if path and isinstance(node.default, Captured):
                yield path, node.default.value

    def unrecorded_defaults(self) -> list[ConfigFieldPath]:
        """Paths whose default value could not be captured."""
        return [path for path, node in self.walk() if path and node.default is UNCAPTURED]

    def overlaps_summary(self, *, limit: int = 10) -> str:
        """Summarize overlapping fields, showing at most ``limit``."""
        overlaps = [
            (path, node)
            for path, node in self.walk()
            if node.has_multiple_origins
            and node.last_origin is not None
            and node.last_origin.kind != "series"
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

    def record_source(
        self,
        path: ConfigFieldPathLike,
        value: Any,
        origin: Origin,
        *,
        ignore: Collection[str] = (),
    ) -> None:
        """Record one structural path update from a source."""
        tokens = ConfigFieldPath(path)
        if not tokens:
            msg = "Cannot record at the provenance tree root."
            raise InvalidValueError(msg)
        if tokens[0] in ignore:
            return
        self._apply_update(tokens, value, origin)

    def _apply_update(self, tokens: ConfigFieldPath, value: Any, origin: Origin) -> None:
        """Assign one already-parsed structural update."""
        if origin.kind == "default":
            msg = "Default origins must be recorded with record_default()."
            raise InvalidValueError(msg)
        node = self
        for token in tokens:
            node = node._require_child(token)
        self._merge_or_replace(node, value, origin)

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

    def _merge_or_replace(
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
                        self._merge_or_replace(node._require_child(key), item, origin)
                return
        node.origins += (origin,)
        replacement = self._build_empty_tree(value)
        node.kind = replacement.kind
        node.children = replacement.children

    def record_source_batch(
        self,
        updates: Iterable[tuple[ConfigFieldPathLike, Any]],
        origin: Origin,
        *,
        ignore: Collection[str] = (),
    ) -> None:
        """Record one source's updates, rejecting overlapping paths."""
        items: list[tuple[ConfigFieldPath, Any]] = []
        for path, value in updates:
            tokens = ConfigFieldPath(path)
            if tokens[0] not in ignore:
                items.append((tokens, value))
        for index, (path, _) in enumerate(items):
            for other, _ in items[index + 1 :]:
                if path == other or path[: len(other)] == other or other[: len(path)] == path:
                    msg = (
                        f"Config paths {path.format()!r} and {other.format()!r} "
                        "conflict within one source."
                    )
                    raise ConfigConflictError(msg)
        for tokens, value in items:
            self._apply_update(tokens, value, origin)

    def _default_target(self, tokens: ConfigFieldPath) -> "ProvenanceNode | None":
        """Navigate to a default node, creating mapping nodes."""
        node = self
        for token in tokens:
            node = node._child(token, create=True)
            if node is None:
                return None
        return node

    def record_default(
        self,
        path: ConfigFieldPathLike,
        value: Any,
        *,
        origin: Origin | None = None,
    ) -> bool:
        """Attach a default payload; return whether it was recorded."""
        assert origin is None or origin.kind == "default"
        tokens = ConfigFieldPath(path)
        if not tokens:
            msg = "Cannot record a default at the provenance tree root."
            raise InvalidValueError(msg)
        node = self._default_target(tokens)
        if node is None or node.origins or node.default is not None:
            return False
        node.default = UNCAPTURED if value is UNCAPTURED else Captured(value)
        if origin is not None:
            node.origins += (origin,)
        return True

    def copy(self) -> "ProvenanceNode":
        """Return a deep copy; default payloads are shared."""
        return ProvenanceNode(
            kind=self.kind,
            origins=self.origins,
            children={key: child.copy() for key, child in self.children.items()},
            default=self.default,
        )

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
        if kind not in get_args(NodeKind):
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
            if (
                not isinstance(default_data, Mapping)
                or len(default_data) != 1
                or not ("captured" in default_data or default_data.get("uncaptured") is True)
            ):
                msg = f"Invalid provenance default payload: {default_data!r}."
                raise DecodingError(msg)
            if "captured" in default_data:
                default = Captured(default_data["captured"])
            else:
                default = UNCAPTURED
        return cls(kind=kind, origins=origins, children=children, default=default)


def _describe_overlap(path: ConfigFieldPath, node: ProvenanceNode) -> str:
    """Describe one field set by more than one source."""
    sources = [str(origin) for origin in node.origins]
    return f"'{path}' ({', '.join(sources[:-1])}; winner {sources[-1]})"
