"""Read and write dictionaries from/to TOML, YAML, and JSON files."""

import json
from collections.abc import Callable, Mapping
from os import PathLike
from pathlib import Path
from typing import Any

import toml
from ruamel.yaml import YAML

from cordage.exceptions import CordageError, DecodingError


def get_loader(extension: str) -> Callable:
    """Return the loader for the given extension."""

    msg = f"Unrecognized file format: '.{extension}' (supported are .toml, .yaml, and .json)."
    if extension == "toml":
        return toml.load
    elif extension in ("yaml", "yml", "yl"):
        return YAML(typ="safe").load
    elif extension == "json":
        return json.load
    else:
        raise DecodingError(msg)


def read_dict_from_file(path: PathLike) -> dict[str, Any]:
    """Read dictionary from toml, yaml, or json file.

    The file-type is inferred from the file extension. Raises
    ``CordageError`` for I/O failures and ``DecodingError`` when the
    file cannot be parsed or does not contain a mapping.
    """
    extension = Path(path).suffix[1:]

    try:
        loader = get_loader(extension)
    except DecodingError as e:
        msg = f"Cannot load {path}: {e}"
        raise DecodingError(msg) from e

    try:
        with open(path, encoding="utf-8") as conf_file:
            data = loader(conf_file)
    except OSError as e:
        msg = f"Cannot read {path}: {e.strerror or e}"
        raise CordageError(msg) from e
    except Exception as e:  # parser errors from toml/yaml/json
        msg = f"Cannot parse {path}: {e}"
        raise DecodingError(msg) from e

    if not isinstance(data, dict):
        msg = (
            f"Cannot parse {path}: expected a mapping at the top level, got {type(data).__name__}"
        )
        raise DecodingError(msg)

    return data


def get_writer(extension: str) -> Callable:
    """Return the writer for the given extension."""

    msg = f"Unrecognized file format: '.{extension}' (supported are .toml, .yaml, and .json)."
    if extension == "toml":
        return toml.dump
    elif extension in ("yaml", "yml", "yl"):
        return YAML(typ="safe").dump
    elif extension == "json":
        return json.dump
    else:
        raise CordageError(msg)


def write_dict_to_file(path: PathLike, data: Mapping[str, Any]) -> None:
    """Write dictionary to toml, yaml, or json file.

    The file-type is inferred from the file extension. Raises
    ``CordageError`` for unsupported formats and I/O failures.
    """
    extension = Path(path).suffix[1:]

    writer = get_writer(extension)

    try:
        with open(path, "w", encoding="utf-8") as conf_file:
            writer(data, conf_file)
    except OSError as e:
        msg = f"Cannot write {path}: {e.strerror or e}"
        raise CordageError(msg) from e
