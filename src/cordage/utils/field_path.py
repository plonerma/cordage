"""Config field paths: typed segments, parser, and canonical writer."""

import re
from typing import TypeAlias

from cordage.exceptions import PathParseError

ConfigFieldPathLike: TypeAlias = tuple[str | int, ...]

# path  := KEY ( "." KEY | INDEX )*
# KEY   := ( "\" ANY | ANY-BUT-".[]\\" )+
#          - "\" ANY: the next character is literal (\. is a key dot)
#          - unescaped .[]\ cannot appear in a key
# INDEX := "[" ( "0" | [1-9][0-9]* ) "]"
_KEY = r"(?:\\.|[^.\[\]\\])+"
_INDEX = r"\[(?:0|[1-9]\d*)\]"

# Grammar recognizer and token union; INDEX first, KEY excludes "[".
_PATH_RE = re.compile(rf"{_KEY}(?:\.{_KEY}|{_INDEX})*")
_TOKEN_RE = re.compile(rf"{_INDEX}|{_KEY}")

# Per-token rewrites.
_UNESCAPE_RE = re.compile(r"\\(.)")
_ESCAPE_KEY_RE = re.compile(r"([.\[\]\\])")


def _escape_key(key: str) -> str:
    """Escape the separator characters in a mapping key."""
    return _ESCAPE_KEY_RE.sub(r"\\\1", key)


def parse_field_path(text: str) -> "ConfigFieldPath":
    """Parse a config field path string into typed segments."""
    if not isinstance(text, str):
        msg = f"Config field path must be a string, got {type(text).__name__}."
        raise PathParseError(msg)
    if not text:
        return ConfigFieldPath(())
    if not _PATH_RE.fullmatch(text):
        msg = f"Invalid config field path: {text!r}."
        raise PathParseError(msg)

    parts: list[str | int] = []
    for token in _TOKEN_RE.finditer(text):
        raw = token.group()
        if raw.startswith("["):
            parts.append(int(raw[1:-1]))
        else:
            parts.append(_UNESCAPE_RE.sub(r"\1", raw))
    return ConfigFieldPath(parts)


def format_field_path(path: ConfigFieldPathLike) -> str:
    """Render a config field path with dotted keys and indices."""
    rendered = ""
    for position, part in enumerate(tuple(path)):
        if isinstance(part, int):
            if part < 0:
                msg = f"Invalid sequence index {part} in config field path."
                raise PathParseError(msg)
            rendered += f"[{part}]"
        elif isinstance(part, str):
            key = _escape_key(part)
            rendered += key if position == 0 else f".{key}"
        else:
            msg = f"Invalid config field path segment of type {type(part).__name__}."
            raise PathParseError(msg)
    return rendered


class ConfigFieldPath(tuple[str | int, ...]):
    """A config field path, stored as typed segments."""

    def __str__(self) -> str:
        return format_field_path(self)

    def __repr__(self) -> str:
        return f"ConfigFieldPath({str(self)!r})"
