"""The output-format registry and dispatch point.

Formats depend on records and leaf utilities only; ``manifest.py`` calls
into this package, never the other way round.
"""

from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cordage.exceptions import CordageError
from cordage.formats import json as json_format
from cordage.formats import rdf as rdf_format

if TYPE_CHECKING:
    from cordage.manifest import Manifest
    from cordage.settings import Settings


JSON_FORMAT = "json"
RDF_FORMAT = "rdf"
DEFAULT_OUT = RDF_FORMAT
DEFAULT_PREFIX = "cordage-"
DEFAULT_MANIFEST_NAME = json_format.DEFAULT_MANIFEST_NAME

_FORMATS = {JSON_FORMAT: json_format, RDF_FORMAT: rdf_format}


def available_formats() -> tuple[str, ...]:
    return tuple(_FORMATS)


def manifest_names() -> tuple[str, ...]:
    """Manifest filenames recognised when scanning without settings."""
    return tuple(fmt.filename() for fmt in _FORMATS.values())


def _get_format(name: str) -> Any:
    try:
        return _FORMATS[name]
    except KeyError:
        msg = f"Unknown output format {name!r}. Available: {', '.join(available_formats())}."
        raise CordageError(msg) from None


def _out_name(settings: "Settings | None") -> str:
    return DEFAULT_OUT if settings is None else settings.out


def save_manifest(manifest: "Manifest") -> None:
    """Write a record using the format named by its settings."""
    _get_format(manifest.settings.out).save_manifest(manifest)


def manifest_path(output_dir: PathLike, settings: "Settings | None" = None) -> Path:
    """Return the manifest path for `output_dir` under `settings`."""
    return _get_format(_out_name(settings)).manifest_path(output_dir, settings)


def load_manifest(
    path: str | PathLike,
    *,
    record_cls: Any,
    settings: "Settings | None" = None,
) -> "Manifest":
    """Read a record from `path`, selecting the format by its name."""
    candidate = Path(path)
    if candidate.is_dir():
        matches = [
            fmt for fmt in _FORMATS.values() if fmt.manifest_path(candidate, settings).is_file()
        ]
    else:
        matches = [fmt for fmt in _FORMATS.values() if candidate.name == fmt.filename(settings)]
    fallback = JSON_FORMAT if settings is None else settings.out
    fmt = matches[0] if matches else _get_format(fallback)
    return fmt.load_manifest(path, record_cls=record_cls, settings=settings)


def check_reserved_names(output_dir: PathLike, settings: "Settings | None" = None) -> None:
    """Refuse an output dir holding files Cordage is going to write."""
    directory = Path(output_dir)
    active = _get_format(_out_name(settings))
    active_name = active.filename(settings)
    prefix = DEFAULT_PREFIX if settings is None else settings.prefix
    reserved = {
        fmt.filename(settings)
        for fmt in _FORMATS.values()
        if fmt.filename(settings) != active_name
    }
    reserved.add(active_name)

    for entry in directory.iterdir():
        if entry.name in reserved or entry.name.startswith(prefix):
            msg = f"Refusing to run in {directory}: {entry.name!r} is a reserved name."
            raise CordageError(msg)
